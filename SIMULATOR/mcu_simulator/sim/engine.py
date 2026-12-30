"""Simulator engine: wires the CPU machine, pin hub, parts and firmware.

Threading model: the engine itself is thread-affine — whoever calls
`run_slice` owns it (the GUI runs a dedicated engine thread and posts events
via `post()`, which are drained between execution chunks).
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import defaultdict, deque
from dataclasses import replace
from functools import partial
from heapq import heappop
from operator import and_, itemgetter
from pathlib import Path

from .boards import CHIP_BOARDS
from .arm.core import Lockup
from .avr.machine import AVRMachine, UNO_3V3, UNO_GROUND, UNO_RESET, UNO_VCC, UNO_VIN
from .esp32 import ESP_BOARDS
from .firmware import load_firmware, FirmwareError
from .light import LightOutput
from .metering import Currents
from .parts import Part
from .parts.analog import Regulator
from .parts.basic import ButtonPart, ResistorPart, SlideSwitchPart
from .parts.integrated import SUPPLIES, ACSupply, DCSupply, LogicIC
from .parts.keypads import KeypadPart
from .part_files import PartFiles
from .parts.neopixels import NeoPixelPart
from .parts.switches import DipSwitchPart
from .pinhub import IDLE_SIEMENS, INPUT_HIGH_VOLTS, PinHub, I2CBus, MCU, board_pin, native_pin
from .isp import BAUD, MISO, MOSI, SCK, ChipLoader, Upload
from .power import (ATTINYS, BOARD_AMPS, KEEPS_RUNNING, MICROBITS, SERVO_KINDS, BoardPower, input_limits, logic_high,
                    resolve_power, supply_loads)
from .soft_i2c import SoftI2C
from .spi import SpiBus
from .stress import BURNING, LOW_BATTERY, stress_readings
from .uart import LineReader, LineSender
from .usb_rail import (ESP_RESTART_SECONDS, RESTART_SECONDS, STEP, USB_VOLTS, led_drive, logic_volts,
                       usb_rails)

ESP_AHEAD = 1300  # bytes that an ESP32 gets in one answer from its SPI
CALM_STEP = .001  # seconds between two ticks of what moves or warms up slowly
DRIFT_STEP = 16_000  # cycles between two looks at loose wires, 1 ms
TIMER_OUTPUT_PINS = {chip: {(pin.port, pin.bit): (num,) for num, pin in chip.PINS.items()} for chip in CHIP_BOARDS.values()}


def closing(part) -> tuple:
    """The pairs of pins that a person can join on this part."""
    if isinstance(part, ButtonPart):
        return ("P", "C"),
    if isinstance(part, SlideSwitchPart):
        return ("C", "1"), ("C", "2")
    return tuple(contact[:2] for contact in part.contacts) if isinstance(part, (DipSwitchPart, KeypadPart)) else ()


class _PartClockEvent:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self):
        self.callback()


class UnoState:
    """One Arduino Uno, ATtiny or micro:bit on the canvas: its processor once a sketch is loaded, and its own light and reset line."""

    def __init__(self, uid, chip, freq):
        self.uid = uid
        self.chip = chip  # the class of its processor
        self.machine: AVRMachine | None = None
        self.i2c: list[SoftI2C] = []  # on the pins that the sketch moves itself
        self.quiet = frozenset()  # their pins, where nothing but the I2C devices needs to see a transfer
        self.pixels = {}  # pin: the NeoPixel at the other end of its wire, which takes the edges on the short way
        self.moved = set()  # those pins that changed since the nets heard of them
        self.light = LightOutput(freq)
        self.firmware_path: str | None = None
        self.firmware_format: str | None = None
        self.started = True  # whether its sketch may run while the simulation does
        self.reset_held = False
        self.reset_pin_low = False      # RES header pulled to GND or driven low
        self.reset_button_down = False  # on-board RESET button held on the canvas
        self.flash = b""  # the program in an ATtiny, which stays there without power
        self.loader: ChipLoader | None = None  # an ATtiny in reset, where a programmer can reach it
        self.upload: Upload | None = None  # what the computer sends through an Uno to an ATtiny right now


class SimulatorEngine:
    CHUNK = 4096  # cycles per execution chunk
    away = False  # whether the circuit runs in a process of its own, see `sim/own_core.py`
    LONGEST_LOOK = 16_000  # cycles, 1 ms: how often the parts are looked at while no board runs, however long the window took
    LINKED_STEP = 256  # Unos that share a signal wire take turns this often, and see each other's edges 16 µs later

    def __init__(self, freq_hz: int = 16_000_000, *, usb_power=True):
        self.freq = freq_hz
        self.board_keys = {MCU: "uno"}
        self.board_amps = {}  # what somebody set for a board's own current, by its id
        self._usb_boards = None if usb_power else frozenset()
        self.listeners: dict[str, list] = {}
        self.live = True
        self.air = None  # the radio of the boards (sim/esp_link.py), which the window sets
        self.files = PartFiles()  # and where its parts keep files
        self._empty_circuit()

    def _empty_circuit(self) -> None:
        self._esp_cycles = 0
        self._esp_clocks = {}
        self._loads_behind = []  # the supply pins that a supply feeds through other parts
        self.esp_held = set()  # ESP32 boards whose reset button is down, so their emulator stands still
        self.hub = PinHub({})
        self.hub.live = self.live
        self.board_power = {}
        self.power_rails = {}
        self.usb_rails = []
        self.browned_out = {}  # board: seconds of steady supply it still needs before it boots again
        self._sag = {}  # board header: its voltage while the USB supply is overloaded
        self._usb_cycles = 0
        self._drifted = 0  # when inputs on loose wires last followed them
        self._free_servos = ()
        self._servo_amps = 0.0
        self.damaged_boards = set()
        self.stress_alerts = {}
        self._measured = None  # what measure() found last, and when
        self._stress_exposure = {}
        self._stress_elapsed = 0.0
        self.circuit_seconds = 0.0
        self.unos: dict[object, UnoState] = {}
        self._cpu = None  # the processor whose clock is the present time while it runs
        self._step = self.CHUNK
        self.running = self._ticking = False
        self.configure_boards(self.board_keys)
        self.hub._now = lambda: self.cpu_cycles() if self.hub.moment is None else self.hub.moment
        self.hub.on_mcu_input = self._on_hub_input
        self.hub.on_load_changed = self._refresh_supply_loads
        self.hub.on_threshold = self._on_threshold
        self.hub.plans = lambda: self.has_clock
        self.hub.measure = self.measure
        self.parts: dict[str, object] = {}
        self.part_order: list[str] = []
        self.wires: list[tuple] = []
        self._part_ticks, self._calm_ticks = {}, {}
        self._alternating = {}  # the supplies whose voltage swings
        self._calm_seconds = 0.0  # since the calm parts ticked last
        self._spi_lines = []  # (SPI port, display, level shifters between them)
        self.inbox: deque = deque()
        self._line_ends, self._senders, self._readers = {}, {}, {}
        self._wiring_dirty = True
        self.refresh_power()

    @property
    def uno_id(self):
        """The first Uno, which every call without a board means."""
        return next(iter(self.unos), None)

    @property
    def machine(self) -> AVRMachine | None:
        return next((uno.machine for uno in self.unos.values()), None)

    @property
    def builtin_light(self) -> LightOutput:
        return self.unos[self.uno_id].light

    @property
    def firmware_path(self) -> str | None:
        return next((uno.firmware_path for uno in self.unos.values()), None)

    def _loaded(self):
        return [uno for uno in self.unos.values() if uno.machine is not None]

    def runs(self, uid) -> bool:
        """Whether this Uno executes its sketch right now."""
        return self.running and uid in self.unos and self._executes(self.unos[uid])

    def _executes(self, uno) -> bool:
        return uno.machine is not None and uno.started and self.powered(uno.uid)

    def configure_boards(self, keys):
        previous = self.board_keys
        for uid, key in previous.items():
            if keys.get(uid) != key:
                self.damaged_boards.discard(uid)
                self.stress_alerts.pop(uid, None)
                self._stress_exposure.pop(uid, None)
        now = self.cpu_cycles()
        self.unos = {uid: self.unos[uid] if uid in self.unos and previous.get(uid) == key
                     else UnoState(uid, CHIP_BOARDS[key], self.freq) for uid, key in keys.items() if key in CHIP_BOARDS}
        if not self._loaded():
            self._esp_cycles = now  # the time goes on when the board that kept it is gone
        self.board_keys = dict(keys)
        self.board_power = {uid: state for uid, state in self.board_power.items()
                            if uid in keys and previous.get(uid) == keys[uid]}
        self.esp_boards = {uid: ESP_BOARDS[key] for uid, key in keys.items() if key in ESP_BOARDS}
        self.esp_board = next(iter(self.esp_boards.values()), None)
        self.hub.logic_volts = {**dict.fromkeys((uid for uid, key in keys.items() if key in ESP_BOARDS or key in MICROBITS), 3.3), **{
            uid: logic_high(keys[uid], state) for uid, state in self.board_power.items() if uid in self.unos and state.source}}
        self.hub.board_inputs = {uid: tuple(input_limits(key)) for uid, key in keys.items()}
        modes, retained = {}, set()
        for uid, key in keys.items():
            headers = CHIP_BOARDS[key].HEADERS if key in CHIP_BOARDS else {UNO_GROUND: "out", UNO_VCC: "in", UNO_3V3: "in"}
            for pin, mode in (dict.fromkeys(self._io_pins(uid), "in") | headers).items():
                terminal = board_pin(uid, pin)
                modes[terminal] = mode
                if previous.get(uid) == key:
                    retained.add(terminal)
        self.running = self.running and any(map(self._executes, self.unos.values()))
        self._wiring_dirty = True
        self.hub.configure_pins(modes, retained)
        self._esp_clocks = {uid: clock for uid, clock in self._esp_clocks.items() if uid in self.esp_boards}
        self.esp_held &= self.esp_boards.keys()

    def _io_pins(self, uid):
        """The pins of a board that its sketch uses, by number."""
        return self.unos[uid].chip.PINS if uid in self.unos else self.esp_boards[uid].gpio_pins

    def set_usb_power(self, boards):
        boards = frozenset(boards)
        if boards != self._usb_boards:
            unplugged = (self.board_keys.keys() if self._usb_boards is None else self._usb_boards) - boards
            self._usb_boards = boards
            for uid in unplugged & self.board_keys.keys():
                if self.powered(uid) and self.board_power[uid].source == "USB":
                    # A supply behind one of these pins now carries the board, which runs on without a restart.
                    for pin, (low, _) in input_limits(self.board_keys[uid]).items():
                        if pin != UNO_VIN and self.hub.release(board_pin(uid, pin)) >= KEEPS_RUNNING * low:
                            break
            self.refresh_power()

    def set_live(self, live):
        """Switch the whole circuit on or off. While it is off no supply delivers anything and every part rests."""
        if live == self.live:
            return
        self.live = self.hub.live = live
        self.set_wires(self.wires, keep=False)
        if not live:
            self._reset_parts()
        for part in self.parts.values() if live else ():
            if isinstance(part, LogicIC):
                part.on_power_up()

    def planned_power(self, usb_boards):
        """What each board would run from once the circuit is on, going by the wiring and the set voltages."""
        supplies = {part.id: part for part in self.parts.values() if isinstance(part, DCSupply)}
        usb_boards = [uid for uid in usb_boards if self.board_keys.get(uid) not in ATTINYS]
        return resolve_power(self.board_keys, usb_boards, self.hub, supplies, use_setpoints=True)[0]

    def powered(self, uid):
        state = self.board_power.get(uid)
        return state is not None and state.ready

    def board_draw(self, uid) -> float:
        """What a board takes for itself, without what its pins hand on."""
        return self.board_amps.get(uid, BOARD_AMPS[self.board_keys[uid]])

    def refresh_power(self, *, regroup=True):
        """Work out what every board runs from. ``regroup`` also follows changed wiring behind the USB plugs."""
        usb = () if not self.live else self.board_keys if self._usb_boards is None else self._usb_boards
        usb = [uid for uid in usb if self.board_keys.get(uid) not in ATTINYS]
        self.hub.share_usb_ground(usb)
        live_boards = {uid: key for uid, key in self.board_keys.items() if uid not in self.damaged_boards}
        parts = self.parts.values()
        supplies = {part.id: part for part in parts if isinstance(part, DCSupply) or isinstance(part, Regulator) and part.is_on
                    } if self.live else {}
        if supplies:
            loads = supply_loads(live_boards, usb, self.hub, supplies, parts, self.board_draw)
            for uid, supply in supplies.items():
                supply.set_load_conductance(loads.get(uid, 0.0))
        power, self.power_rails = resolve_power(live_boards, usb, self.hub, supplies,
                                                running={uid for uid, state in self.board_power.items() if state.ready})
        power.update({uid: BoardPower(issue="Board damaged. Correct the circuit and reset the simulation.")
                      for uid in self.damaged_boards})
        power.update({uid: replace(power[uid], brownout=True, issue=(
            "USB power dropped too low, so the board is restarting. Give the servos their own supply."))
            for uid in self.browned_out if uid in power and power[uid].ready})
        if power == self.board_power:
            if regroup:
                self._group_usb_loads(usb)
            if not self.live:
                self.emit("power_changed")  # what the boards would run from may still differ
            return
        previous, self.board_power = self.board_power, power
        for uid, state in power.items():
            if state == previous.get(uid):
                continue
            key = self.board_keys[uid]
            outputs = state.outputs()
            high = logic_high(key, state)
            if uid not in self.esp_boards and state.source and self.hub.logic_volts.get(uid, USB_VOLTS) != high:
                self.hub.logic_volts[uid] = high  # its pins drive as high as its supply
                for pin in self._io_pins(uid):
                    if (net := self.hub.term_net.get((MCU, board_pin(uid, pin)))) is not None:
                        self.hub.recompute(self.hub.nets[net])
            for pin in (UNO_VCC, UNO_3V3):
                voltage = outputs.get(pin)
                if voltage is not None:
                    voltage = self._sag.get(board_pin(uid, pin), voltage)
                self.hub.mcu_update(board_pin(uid, pin), mode="out" if voltage is not None else "in",
                                    level=int(voltage is not None), rail_voltage=voltage)
            if not state.ready:
                for pin in self._io_pins(uid):
                    self.hub.mcu_update(board_pin(uid, pin), mode="in", level=0, pull=False,
                                        duty=None, freq=None, pwm_value=None)
                if uid in self.unos and uid in previous and previous[uid].ready:
                    self._esp_clocks.clear()  # remaining boards carry the circuit time on from here
                    self.reset(preserve_circuit=True, board_id=uid)
            elif (uno := self.unos.get(uid)) is not None and uno.machine is not None and not (uid in previous and previous[uid].ready):
                self._read_pins(uno)  # pull-ups on the board itself hold their pins from now on
        self.running = self.running and any(map(self._executes, self.unos.values()))
        if regroup:
            self._group_usb_loads(usb)
        self.emit("power_changed")

    # ── USB supply ───────────────────────────────────────────────────────────
    def _group_usb_loads(self, usb):
        previous = {rail.uids: rail for rail in self.usb_rails}
        self.usb_rails = usb_rails(self, [uid for uid in usb if uid in self.board_power])
        fed = {uid for rail in self.usb_rails for uid in rail.boards}
        for rail in self.usb_rails:
            if (old := previous.get(rail.uids)) is not None:
                rail.volts, rail.reading, rail.fuses = old.volts, old.reading, old.fuses
        loose = {key for key in self._sag if (key[0] if isinstance(key, tuple) else MCU) not in fed}
        for key in loose:
            del self._sag[key]
        self._set_rail_volts({uid: (USB_VOLTS, USB_VOLTS) for uid in self.board_keys if uid not in fed})
        for rail in self.usb_rails:
            self._publish(rail)
        served = {part.id for rail in self.usb_rails for part in rail.servos}
        self._free_servos = tuple(part for part in self.parts.values()
                                  if part.KIND in SERVO_KINDS and part.id not in served)
        if self.browned_out.keys() - fed:
            self.browned_out = {uid: left for uid, left in self.browned_out.items() if uid in fed}
            self.refresh_power(regroup=False)

    def _publish(self, rail):
        for uid, key in rail.boards.items():
            volts = rail.volts, logic_volts(key, rail.volts)
            if uid in rail.uids:
                self._sag[board_pin(uid, UNO_VCC)] = volts[0]
            if rail.inputs[uid] == UNO_VCC:
                self._sag[board_pin(uid, UNO_3V3)] = volts[1]
        self._set_rail_volts({uid: (rail.volts, logic_volts(key, rail.volts)) for uid, key in rail.boards.items()})

    def _set_rail_volts(self, boards):
        """Show the present supply voltages on the headers and in what the pins can still drive."""
        changed = set()
        for uid, (five, three) in boards.items():
            strengths = {UNO_VCC: led_drive(five, USB_VOLTS), UNO_3V3: led_drive(three, 3.3)}
            pin_strength = strengths[UNO_3V3 if self.board_keys[uid] != "uno" and self.hub.logic_volts.get(uid, USB_VOLTS) < 4 else UNO_VCC]
            for pin in (*self._io_pins(uid), UNO_VCC, UNO_3V3):
                terminal = board_pin(uid, pin)
                if (state := self.hub.mcu.get(terminal)) is None:
                    continue
                strength = strengths.get(pin, pin_strength)
                volts = self._sag.get(terminal, state.get("rail_voltage")) if pin in strengths else None
                sagged = volts is not None and state.get("rail_voltage") is not None and volts != state["rail_voltage"]
                if strength == state.get("strength", 1.0) and not sagged:
                    continue
                state["strength"] = strength
                if sagged:
                    state["rail_voltage"] = volts
                if state["mode"] == "out":
                    changed.add(self.hub.term_net.get((MCU, terminal)))
        # Joined headers change together, so they never read as two supplies that fight.
        for nid in changed - {None}:
            self.hub.recompute(self.hub.nets[nid])
        for uno in self.unos.values() if changed else ():
            if uno.uid in boards and uno.chip.LIGHT_PIN is not None:
                self._refresh_mcu_pin_states(uno, (uno.chip.LIGHT_PIN,))

    def _uno_volts(self, uid):
        """The supply that the board's ADC compares with."""
        volts = self.hub.logic_volts.get(uid, USB_VOLTS)
        return next((min(volts, rail.volts) for rail in self.usb_rails if uid in rail.boards), volts)

    def _on_threshold(self, at) -> None:
        """Let a part that waits for a voltage act on time, when that is before the next look at the capacitors."""
        if at - self.cpu_cycles() <= self.CHUNK:
            self.add_scheduled(None, at, self.hub.charge)

    def _advance_power(self):
        """Move the servo motors on and let the USB voltage follow what the parts draw."""
        cycles = self.cpu_cycles()
        elapsed = (cycles - self._usb_cycles) / self.freq
        if 0 <= elapsed < STEP:
            return
        self._usb_cycles = cycles
        if elapsed < 0 or not self.live:
            return
        steps = min(25, int(elapsed / STEP))
        for _ in range(steps):
            self._power_step(elapsed / steps)
        if self.hub.turned:  # a transistor or a regulator switched
            self._refresh_supply_loads()
        if self.hub.draws:
            self._feed(elapsed)

    def _feed(self, seconds):
        """Boards and modules whose supply comes through other parts, such as a rectifier, a regulator or a diode."""
        hub = self.hub
        noticed = hub.feed(seconds)
        drew = [hub.set_draw(ends, self._takes(ends)) for ends in tuple(hub.draws)]
        behind = [(net, ground) for net, ground, _ in hub.loads_behind()]
        if any(drew) or behind != self._loads_behind:  # a supply also loses what a USB plug feeds from now on
            self._loads_behind = behind
            self._refresh_supply_loads()
        elif noticed:
            self.refresh_power(regroup=False)

    def _takes(self, ends) -> float:
        """What a board or module takes in now, in siemens. A regulator hands on the current that it takes in."""
        (uid, positive), volts = ends[0], self.hub.fed.get(ends, 0.0)
        if (part := self.parts.get(uid)) is not None:
            volts = max(volts, part.SUPPLY_MIN, 1.0)
            return max(IDLE_SIEMENS, part.load_amps(volts) / volts)
        uid, pin = self.board_of(positive), native_pin(positive)
        if uid in self.damaged_boards:
            return IDLE_SIEMENS
        amps, state = self.board_draw(uid), self.board_power.get(uid)
        if state is not None and state.ready and state.source == pin:
            hub, nets = self.hub, self.hub.term_net
            gives = {nets[MCU, key] for key, pins in hub.mcu.items() if self.board_of(key) == uid
                     and native_pin(key) != UNO_GROUND and pins["mode"] == "out"}
            amps += sum(hub.amps_out(hub.nets[nid]) for nid in gives)
            amps += sum(part.load_amps(hub.supply_voltage(part.id, implicit=False)) for part in self.parts.values()
                        if not part.broken and nets.get((part.id, "VCC")) in gives)
        return amps / max(volts, input_limits(self.board_keys[uid])[pin][0])

    def _power_step(self, seconds):
        restarted = False
        for rail in self.usb_rails:
            volts = rail.volts
            rail.step(seconds)
            if rail.volts != volts:
                self._publish(rail)
            for uid, key in rail.boards.items():
                if uid in self.damaged_boards:
                    continue
                limit = rail.reset_volts(uid)
                if rail.volts < limit:
                    if uid not in self.browned_out:
                        rail.reading.resets += 1
                        restarted = True
                        self.emit("brownout", board_id=uid)
                    self.browned_out[uid] = RESTART_SECONDS.get(key, ESP_RESTART_SECONDS)
                elif uid in self.browned_out and rail.volts > limit + .1:
                    self.browned_out[uid] -= seconds
                    if self.browned_out[uid] <= 0:
                        del self.browned_out[uid]
                        restarted = True
        if self._free_servos:
            amps = 0.0
            for servo in self._free_servos:
                servo.follow_command()
                volts = servo.hub.supply_voltage(servo.id)
                servo.run_motor(volts, seconds)
                amps += servo.load_amps(volts)
            if abs(amps - self._servo_amps) > .005:
                self._servo_amps = amps
                self.refresh_power(regroup=False)  # an external supply shows and limits this current
        if restarted:
            self.refresh_power(regroup=False)

    @property
    def undervolt(self):
        """The warning of every board whose USB supply is, or was a moment ago, overloaded."""
        return {uid: rail.alert() for rail in self.usb_rails if rail.reading.warning for uid in rail.uids}

    @property
    def overloads(self):
        """The warning of every bench supply that the circuit asks for more than its limits, or did a moment ago."""
        return {uid: part.alert() for uid, part in self.parts.items() if isinstance(part, DCSupply) and part.warning}

    @property
    def _power_alerts(self):
        return self.undervolt | self.overloads | {uid: state.short_alert(self.board_keys[uid]) for uid, state in self.board_power.items()
                                                  if state.shorted}

    @property
    def alerts(self):
        """Every warning about a board or part, by its id."""
        return self._power_alerts | self.stress_alerts

    @property
    def map_alerts(self):
        """The warnings that the map shows. A part above its rating but not yet above its damage limit gets no label."""
        return self._power_alerts | {uid: alert for uid, alert in self.stress_alerts.items()
                                     if alert[2] or alert[0].startswith((BURNING, LOW_BATTERY))}

    def usb_reading(self, uid):
        """The live voltage and current of the board's USB supply, in a text of constant length."""
        rail = next((rail for rail in self.usb_rails if uid in rail.uids), None)
        if rail is None:
            return ""
        return f"USB · {rail.reading.volts:.1f} V · {rail.reading.amps:.2f} A of {rail.limit:g} A"

    @property
    def stress_exposure(self):
        """How close each overloaded part is to breaking, from 0 to 1."""
        return self._stress_exposure

    def measure(self) -> Currents:
        """The volts, amperes and watts of every part, worked out at most ten times in a second of the circuit."""
        if self._measured is None or self.hub.stale or not 0 <= self.circuit_seconds - self._measured[1] < .1:
            self._measured, self.hub.stale = (Currents(self), self.circuit_seconds), False
            for uid, part in self.parts.items():
                if part.KIND == "multimeter":
                    part.reading, part.over = self._measured[0].meter(part)
                elif isinstance(part, SUPPLIES):
                    part.measured = self._measured[0].part(uid)
        return self._measured[0]

    def advance_stress(self, seconds):
        self.circuit_seconds += seconds
        self._stress_elapsed += seconds
        if self._stress_elapsed < .1:
            return
        elapsed, self._stress_elapsed = self._stress_elapsed, 0.0
        readings = stress_readings(self)
        alerts = {uid: alert for uid, alert in self.stress_alerts.items() if alert[2]}
        exposure = {}
        changed = []
        board_failed = False
        for uid in readings.keys() | self._stress_exposure.keys():
            previous = self._stress_exposure.get(uid, 0.0)
            sample = readings.get(uid)
            if sample is not None and sample.reading > sample.limit + 1e-6:
                # shortcut: progressively faster failure under higher overload, use thermal data for exact timing.
                overload = sample.severity - 1
                amount = previous + elapsed / max(.75, 2 / (overload + .15))
                if amount >= 1:
                    alerts[uid] = sample.alert(broken=True)
                    if (part := self.parts.get(uid)) is not None:
                        part.broken = True
                        part.on_clock_reset()
                        changed.append(part)
                    else:
                        self.damaged_boards.add(uid)
                        board_failed = True
                    continue
            else:
                amount = max(0.0, previous - elapsed / 2)
            if amount:
                exposure[uid] = amount
            if sample is not None:
                alerts[uid] = sample.alert()
        self.stress_alerts, self._stress_exposure = alerts, exposure
        if changed or board_failed:
            self._update_after_damage(changed)

    def _update_after_damage(self, changed):
        for part in changed:
            if hasattr(part, "on_rewire"):
                part.on_rewire()
        self.hub.conductors_changed()
        self._measured = None

    def _reset_parts(self):
        repaired = [part for part in self.parts.values() if part.broken]
        boards_repaired = bool(self.damaged_boards)
        self.damaged_boards.clear()
        self.stress_alerts.clear()
        self._stress_exposure.clear()
        self._stress_elapsed = 0.0
        self.circuit_seconds = 0.0
        for part in self.parts.values():
            part.broken = part.on_esp_bus = False
            part.on_clock_reset()
        for rail in self.usb_rails:
            rail.clear()
            self._publish(rail)
        if self.browned_out:
            self.browned_out.clear()
            self.refresh_power(regroup=False)
        if repaired or boards_repaired:
            self._update_after_damage(repaired)

    # ── events ───────────────────────────────────────────────────────────────
    def on(self, event: str, fn) -> None:
        self.listeners.setdefault(event, []).append(fn)

    def emit(self, event: str, **data) -> None:
        for fn in self.listeners.get(event, ()):
            try:
                fn(**data)
            except Exception:
                pass

    def post(self, fn) -> None:
        """Queue a callable to run on the engine thread between chunks."""
        self.inbox.append(fn)

    def take_input(self) -> None:
        """Do what was posted, such as the press of a button."""
        while self.inbox:
            try:
                self.inbox.popleft()()
            except Exception:
                pass

    # ── firmware ─────────────────────────────────────────────────────────────
    def load_firmware(self, path: str | Path, *, start=True, keep_clock=False, board_id=None) -> dict:
        """Put a program on an Uno. ``keep_clock`` leaves the rest of a running circuit undisturbed."""
        uno = self.unos.get(self.uno_id if board_id is None else board_id)
        if uno is None:
            raise FirmwareError("Place an Arduino Uno, an ATtiny or a micro:bit before loading its sketch.")
        try:
            image, fmt = load_firmware(path, uno.chip.FLASH_BYTES)
        except FirmwareError as exc:
            raise FirmwareError(str(exc)) from exc
        self._build_machine(uno, image, keep_clock=keep_clock)
        uno.flash = bytes(image)
        uno.firmware_path = str(path)
        uno.firmware_format = fmt
        uno.started = start
        self.running = (start or self.running) and any(map(self._executes, self.unos.values()))
        return {"format": fmt, "bytes": uno.chip.FLASH_BYTES}

    def unload_firmware(self, board_id=None) -> None:
        uno = self.unos.get(self.uno_id if board_id is None else board_id)
        if uno is None:
            return
        self.reset(preserve_circuit=True, board_id=uno.uid)
        now = self.cpu_cycles()
        uno.machine = uno.firmware_path = uno.firmware_format = None
        uno.flash = b""
        if not self._loaded():
            self._esp_cycles = now
        self.running = self.running and any(map(self._executes, self.unos.values()))

    def _build_machine(self, uno, image: bytearray, *, keep_clock=False) -> None:
        machine = uno.chip(image)
        machine.on_watchdog_reset = lambda reason: self._on_watchdog_reset(uno.uid, reason)
        if not keep_clock:
            for part in self.parts.values():
                part.on_clock_reset()
        if keep_clock or any(other is not uno for other in self._loaded()):
            events = self._part_events(uno)
            machine.cpu.cycles = self.cpu_cycles()
            machine.reset(preserve_clock=True)
            self._restore_part_events(machine.cpu, events if keep_clock else ())
        else:
            self._restart_clock()
        if not keep_clock:
            self._hang_up(uno.uid)
        uno.machine = machine
        uno.light.clear()
        if machine.usart is not None:
            machine.usart.on_byte_tx = lambda byte: self._to_usb(uno, byte)
            machine.usart.on_config = lambda baud: baud and self.emit("baud", baud=baud, board_id=uno.uid)
        if (radio := getattr(machine, "radio", None)) is not None:
            radio.on_send = lambda *packet: self._on_air(uno, packet)
        machine.attach_volts(lambda pin: self.hub.pin_voltage(board_pin(uno.uid, pin)), lambda: self._uno_volts(uno.uid))
        for timer in machine.timers:
            timer.on_output = lambda timer, channel: self._on_timer_output(uno, timer, channel)
        # GPIO port writes → pin hub
        for cfg, port in machine.ports.items():
            port.listeners.append(self._make_port_listener(uno, cfg, port))
        self._read_pins(uno)
        self._rewire_i2c()

    def _on_air(self, sender, packet) -> None:
        """A micro:bit sent a packet by radio, which reaches every other one that runs."""
        for other in self._loaded():
            if other is not sender and self._executes(other) and (radio := getattr(other.machine, "radio", None)) is not None:
                radio.hear(*packet)

    def _on_watchdog_reset(self, uid, reason: str) -> None:
        def reset_board():
            self.reset(preserve_circuit=True, board_id=uid)
            self.emit("reset", reason=reason, board_id=uid)
        self.post(reset_board)

    # ── parts ────────────────────────────────────────────────────────────────
    def add_part(self, part) -> None:
        self._register_part(part)
        self.set_wires(self.wires)

    def _register_part(self, part) -> None:
        part.hub = self.hub
        part.emit = self.emit
        part.files = self.files
        self.parts[part.id] = part
        self.part_order.append(part.id)
        if getattr(type(part), "tick", Part.tick) is not Part.tick:
            (self._calm_ticks if part.CALM else self._part_ticks)[part.id] = part.tick
        if isinstance(part, ACSupply):
            self._alternating[part.id] = part
        self.hub.register_part(part)
        self._wiring_dirty = True
        if hasattr(part, "on_attached"):
            try:
                part.on_attached(self)
            except Exception:
                pass

    def replace_circuit(self, parts, wires: list[tuple], *, keep_firmware=False, board_key=None,
                        board_keys=None) -> None:
        for part in self.parts.values():
            part.destroy()
            if keep_firmware:
                self.hub.unregister_part(part.id)
        if keep_firmware:
            for uid in self.parts:
                self.stress_alerts.pop(uid, None)
                self._stress_exposure.pop(uid, None)
            self.parts.clear()
            self.part_order.clear()
            self._part_ticks.clear()
            self._calm_ticks.clear()
            self._alternating.clear()
            if board_keys is not None:
                self.configure_boards(board_keys)
        else:
            if board_keys is not None:
                self.board_keys = dict(board_keys)
            elif board_key is not None:
                self.board_keys = {MCU: board_key}
            self._empty_circuit()
        for part in parts:
            self._register_part(part)
        self.set_wires(wires, keep=False)

    def change_circuit(self, parts, wires: list[tuple], board_keys) -> None:
        """Take over a changed circuit while this one is on. The parts and boards in both keep the state they are in."""
        self._exchange(parts, board_keys)
        self.set_wires(wires)

    def _exchange(self, parts, board_keys) -> None:
        stay = {part.id for part in parts if self.parts.get(part.id) is part}
        for uid in [uid for uid in self.parts if uid not in stay]:
            self._forget_part(uid)
        if board_keys != self.board_keys:
            SimulatorEngine.configure_boards(self, board_keys)
        for part in parts:
            if part.id not in stay:
                self._register_part(part)

    def remove_part(self, part_id: str) -> None:
        if part_id in self.parts:
            self._forget_part(part_id)
            self.set_wires(self.wires)

    def _forget_part(self, part_id: str) -> None:
        part = self.parts.pop(part_id)
        if part_id in self.part_order:
            self.part_order.remove(part_id)
        self._part_ticks.pop(part_id, None)
        self._calm_ticks.pop(part_id, None)
        self._alternating.pop(part_id, None)
        self.stress_alerts.pop(part_id, None)
        self._stress_exposure.pop(part_id, None)
        self.wires = [w for w in self.wires
                      if w[0][0] != part_id and w[1][0] != part_id]
        try:
            part.destroy()
        except Exception:
            pass
        self.hub.unregister_part(part_id)

    def set_wires(self, wires: list[tuple], *, keep=True) -> None:
        """Wire the circuit anew. While it is on, whatever the change does not reach keeps the state it is in."""
        self.wires = list(wires)
        self.hub.rebuild(self.wires, keep=keep and self.live, still=self._still)
        self._refresh_supply_loads()
        self._wiring_dirty = True

    @property
    def _still(self) -> bool:
        """Whether no time passes, as in Pause, so that nothing measures the circuit anew by itself."""
        return not (self.running or self._ticking)

    def contact_changed(self) -> None:
        """A button joined or parted two circuits. Everything else keeps the state it is in."""
        self.hub.rebuild(self.wires, keep=True, still=self._still)
        self._refresh_supply_loads()

    def terminals_changed(self, part) -> None:
        """A part has more or fewer pins now, such as a relay board with another number of channels."""
        self.hub.register_part(part)
        pins = part.terminals()
        self.set_wires([wire for wire in self.wires if all(end[0] != part.id or end[1] in pins for end in wire)])

    def _refresh_supply_loads(self):
        self._measured, self.hub.turned = None, False  # what switches because of the new voltages counts the next time
        for part in self.parts.values():
            if isinstance(part, SUPPLIES):
                part.refresh_load(self.parts.values())
        self.refresh_power()

    def part(self, part_id: str):
        return self.parts.get(part_id)

    @property
    def has_clock(self) -> bool:
        """Whether a processor counts the cycles, so that a part can plan something for one of them."""
        return any(map(self._executes, self.unos.values()))

    def add_scheduled(self, part_id: str, at_cycles: int, fn) -> None:
        """Parts schedule waveform events on the CPU clock. `at_cycles` is an
        absolute simulation-cycle timestamp."""
        cpu = self._cpu or (self.machine.cpu if self.machine else next((uno.machine.cpu for uno in self._loaded()), None))
        if cpu is not None:
            delay = max(1, at_cycles - self.cpu_cycles())
            cpu.add_clock_event(_PartClockEvent(fn), delay)

    # ── I2C wiring ───────────────────────────────────────────────────────────
    def _rewire_i2c(self) -> None:
        """Give each Uno the bus of the I2C parts that share its SDA and SCL nets, and a display its SPI bytes."""
        self._spi_lines = []
        for uno in self._loaded():
            if uno.chip.I2C_PINS:
                bus = self._i2c_bus(uno.uid, uno.chip.I2C_PINS["SDA"], uno.chip.I2C_PINS["SCL"])
                uno.machine.bus_lookup = lambda bus=bus: bus if bus.devices else None
            self._wire_soft_i2c(uno)
            spi = uno.machine.spi
            spi.sink = spi.exchange = None
            if (bus := self._spi_bus(uno)) is not None:
                self._spi_lines.append((spi, bus))
            uno.pixels = {num: part for num in uno.chip.PINS if (part := self._pixel_at((MCU, board_pin(uno.uid, num)))) is not None}
        for part in self.parts.values():
            if isinstance(part, NeoPixelPart):
                part.next_in_line = self._pixel_at((part.id, "DOUT"))
                part.direct = any(part in uno.pixels.values() for uno in self._loaded())
        self._pass_spi()

    def _pixel_at(self, start):
        """The NeoPixel whose DIN is at the other end of this wire, also behind a resistor or a level shifter."""
        net = self.hub.nets.get(self.hub.term_net.get(start))
        while net is not None:
            others = [other for other in net.ends if other != start]
            part = self.parts.get(others[0][0]) if len(others) == 1 else None
            if isinstance(part, NeoPixelPart):
                return part if others[0][1] == "DIN" else None
            if part is not None and part.KIND == "resistor" and part.resistance <= 2000:
                start = part.id, "2" if others[0][1] == "1" else "1"
            elif isinstance(part, LogicIC) and (output := part.repeats(others[0][1])) is not None:
                start = part.id, output
            else:
                return None
            net = self.hub.nets.get(self.hub.term_net.get(start))
        return None

    def esp_pixels(self, uid, pin, data: bytes) -> None:
        """The colors that an ESP32's RMT sent on a pin. Its pulses are too short for the samples of its pins."""
        self._rewire_if_dirty()
        if self.powered(uid) and (part := self._pixel_at((MCU, board_pin(uid, pin)))) is not None:
            part.on_esp_bus = True
            part.show(data)
            self.hub.sent[MCU, board_pin(uid, pin)] = f"{data[-1]:08b}" if data else "0"

    def _wire_soft_i2c(self, uno) -> None:
        """Find the I2C parts on any two pins of a board, for a sketch that moves the lines itself."""
        nets, numbers, found = self.hub.term_net, {}, {}
        for num in uno.chip.PINS:
            numbers.setdefault(nets.get((MCU, board_pin(uno.uid, num))), num)
        for part in self.parts.values():
            if getattr(part, "i2c_address", None) is None:
                continue
            pins = tuple(numbers.get(nets.get((part.id, pin))) for pin in ("SDA", "SCL"))
            if None not in pins and pins[0] != pins[1]:
                found.setdefault(pins, self._i2c_bus(uno.uid, *pins))
        uno.i2c = [SoftI2C(uno.machine, bus, *pins) for pins, bus in found.items()]
        uno.quiet = frozenset(num for pins in found for num in pins if all(self._only_i2c(uno.uid, pin) for pin in pins))
        for lines in uno.i2c:
            for num in lines.pins:
                if num in uno.quiet:
                    uno.machine.set_external_input(num, True)  # held high by the pull-ups on the modules

    def _only_i2c(self, uid, num) -> bool:
        """Whether nothing but I2C parts and their pull-up resistors is on a pin's wire."""
        here = MCU, board_pin(uid, num)
        others = [self.parts.get(end[0]) for end in self.hub.nets[self.hub.term_net[here]].ends if end != here]
        return all(part is not None and (part.KIND == "resistor" or getattr(part, "i2c_address", None) is not None)
                   for part in others)

    def _i2c_bus(self, uid, sda, scl) -> I2CBus:
        """The I2C parts whose two wires lead to these pins of a board."""
        bus, term_net = I2CBus(), self.hub.term_net
        sda, scl = (term_net.get((MCU, board_pin(uid, pin))) for pin in (sda, scl))
        for part in self.parts.values():
            address = getattr(part, "i2c_address", None)
            if (address is not None and None not in (sda, scl) and sda != scl
                    and term_net.get((part.id, "SDA")) == sda and term_net.get((part.id, "SCL")) == scl):
                bus.attach(address, part)
        return bus

    def esp_i2c(self, uid, sda, scl, address, data, wanted) -> bytes | None:
        """One transfer of an ESP32: the bytes that it read, or None when nothing answered."""
        if not self.powered(uid):
            return None
        bus, answer = self._i2c_bus(uid, sda, scl), bytearray()
        self._note_sent(uid, scl, sda, data[-1] if data else address << 1 | bool(wanted))
        if data or not wanted:
            if not bus.write_address(address << 1):
                return None
            bus.current.on_esp_bus = True
            if not all(map(bus.write_byte, data)):
                bus.stop()
                return None
        if wanted:
            if not bus.write_address(address << 1 | 1):
                return None
            bus.current.on_esp_bus = True
            answer.extend(bus.read_byte(number < wanted - 1)[0] for number in range(wanted))
        bus.stop()
        return bytes(answer)

    def esp_spi(self, uid, clock_rests_high, runs, miso=None) -> bytes:
        """What an ESP32 sent on its SPI: runs of bytes, each with its two pins and the levels of all output pins.

        With ``miso`` it waits for the answers to the last run on that pin. It gets them, and as many of the following ones
        as are certain, so that it need not ask for each byte."""
        length = len(runs[-1][3]) if miso is not None else 0
        answer = b"\xff" * length
        if not self.powered(uid):
            return answer
        found, last = {}, {}
        for number, (sck, mosi, levels, data) in enumerate(runs, 1):
            if (sck, mosi) not in found:
                found[sck, mosi] = self._esp_devices(uid, sck, mosi)
            chosen = []
            for device, lines in found[sck, mosi]:
                for name, key in lines:
                    device.told = device.told or name == "CS"
                    device.line(name, levels >> native_pin(key) & 1)
                    last[key] = levels
                if device.selected and device.awake:
                    chosen.append(device)
            asked = length and number == len(runs)
            for device in chosen:
                if asked and device.answers and self._joined_to(device, "MISO", uid, miso):
                    given = device.exchange_all(data)
                    answer = bytes(map(and_, answer, given)) if len(chosen) > 1 else given
                    if len(chosen) == 1:
                        answer += device.ahead(ESP_AHEAD - length)
                else:
                    device.write(data, clock_rests_high)
            if data:
                self._note_sent(uid, sck, mosi, data[-1])
        for key, levels in last.items():  # the emulator reports its pins later than this
            self.hub.mcu_update(key, mode="out", level=levels >> native_pin(key) & 1, pull=False,
                                duty=None, freq=None, pwm_value=None)
        return answer

    def _joined_to(self, device, line, uid, pin) -> bool:
        """Whether a line of a chip leads straight to this pin of a board."""
        net = self.hub.term_net.get((device.part.id, device.pins[line]))
        return net is not None and net == self.hub.term_net.get((MCU, board_pin(uid, pin)))

    def esp_spi_readers(self, uid) -> tuple[int, bool]:
        """The pins that select a chip with an answer while they are LOW, as bits, and whether one is there without such a pin.
        A board need not wait for anything while none of them is selected."""
        pins, always = 0, False
        for device in self._spi_devices():
            if device.answers and self._board_pins(uid, (device.part.id, device.pins["MISO"])):
                if chosen := self._board_pins(uid, (device.part.id, device.pins["CS"])):
                    pins |= 1 << chosen[0]
                else:
                    always = True
        return pins, always

    def _board_pins(self, uid, end) -> list[int]:
        """The GPIO pins of a board on the net of this terminal."""
        net = self.hub.nets.get(self.hub.term_net.get(end))
        return [native_pin(key) for kind, key in net.members if kind == MCU and self.board_of(key) == uid
                and isinstance(native_pin(key), int)] if net is not None else []

    def _note_sent(self, uid, clock, data, byte, *, lowest_first=False) -> None:
        """Keep the newest byte on two wires for the charges on the map. A clock goes up and down with every bit."""
        bits = f"{byte:08b}"
        self.hub.sent[MCU, board_pin(uid, clock)] = "10"
        self.hub.sent[MCU, board_pin(uid, data)] = bits[::-1] if lowest_first else bits

    def _esp_devices(self, uid, sck, mosi) -> list:
        """The chips on two pins of a board, each with the pins of that board on its lines beside the bus."""
        term_net, found = self.hub.term_net, []
        clock, data = (term_net.get((MCU, board_pin(uid, pin))) for pin in (sck, mosi))
        for device in self._spi_devices() if None not in (clock, data) else ():
            uid_of, pins = device.part.id, device.pins
            if term_net.get((uid_of, pins["SCK"])) == clock and term_net.get((uid_of, pins["MOSI"])) == data:
                device.part.on_esp_bus = True
                found.append((device, [(name, board_pin(uid, pin)) for name in pins if name not in ("SCK", "MOSI", "MISO")
                                       for pin in self._board_pins(uid, (uid_of, pins[name]))]))
        return found

    def _spi_devices(self) -> list:
        """Every chip with an SPI bus. A part can hold several."""
        return [device for part in self.parts.values() for device in getattr(part, "spi_devices", ())]

    def _spi_bus(self, uno) -> SpiBus | None:
        """What takes whole bytes from an Uno's SPI port, with the level shifters on the way: the chips that share the wires
        with nothing else.

        shortcut: any other circuit there gets every bit through its nets, which takes about fifty times as long."""
        pins = {name: (MCU, board_pin(uno.uid, uno.chip.SPI_PINS[name])) for name in ("SCK", "MOSI", "MISO") if name in uno.chip.SPI_PINS}
        clocks, shifters = self._ends_of(pins["SCK"])
        inputs, more = self._ends_of(pins["MOSI"])
        shifters += more
        devices = [device for device in self._spi_devices() if (device.part.id, device.pins["SCK"]) in clocks]
        if (not devices or clocks != {(device.part.id, device.pins["SCK"]) for device in devices}
                or inputs != {(device.part.id, device.pins["MOSI"]) for device in devices}):
            return None
        answers = {}
        for device in devices:
            if device.answers and self.hub.term_net.get((device.part.id, device.pins["MISO"])) is not None:
                ends, more = self._ends_of((device.part.id, device.pins["MISO"]))
                answers[device] = ends
                shifters += more
        if answers:
            own = {(device.part.id, device.pins["MISO"]) for device in devices if device.answers}
            if any(ends - own - {pins.get("MISO")} for ends in answers.values()):
                return None
        silent = [device for device in devices if pins.get("MISO") not in answers.get(device, ())]
        bus = SpiBus(devices, shifters, silent)
        return bus if bus.alone is not None or uno.machine.spi.SHARES else None

    def _pass_spi(self) -> None:
        """Work through the bytes that came since the last time. While a level shifter is off, bits go through the nets."""
        for spi, bus in self._spi_lines:
            bus.flush()
            alone = bus.alone
            spi.sink = alone.waiting if alone is not None and bus.closed else None
            spi.exchange = bus.exchange if alone is None and bus.closed else None

    def _ends_of(self, start) -> tuple[set, list]:
        """What the wire at a pin leads to, also behind level shifters, and those as (chip, output)."""
        ends, chips, left, seen = set(), [], [start], set()
        while left:
            here = left.pop()
            if here in seen or (net := self.hub.nets.get(self.hub.term_net.get(here))) is None:
                continue
            seen.add(here)
            for other in net.ends:
                if other == here:
                    continue
                chip = self.parts.get(other[0])
                output = chip.repeats(other[1]) if isinstance(chip, LogicIC) else None
                if output is None:
                    ends.add(other)
                else:
                    chips.append((chip, output))
                    left.append((chip.id, output))
        return ends, chips

    # ── MCU ↔ hub plumbing ───────────────────────────────────────────────────
    def _make_port_listener(self, uno, cfg, port):
        pins = [(num, 1 << pin.bit, board_pin(uno.uid, num)) for num, pin in uno.chip.PINS.items() if pin.port is cfg]
        spi, spi_pins = uno.machine.spi, uno.chip.SPI_PINS.values()

        def listener(value, old):
            busy = [lines.follow() for lines in uno.i2c]
            diffs = value ^ old
            ddr = port.last_ddr
            for num, mask, key in pins:
                if num in uno.pixels and ddr & mask and self.hub.mcu[key]["mode"] == "out":
                    if diffs & mask:  # far too many edges for the nets, which hear of the last one
                        uno.pixels[num].edges.append((uno.machine.cpu.cycles, bool(value & mask)))
                        uno.moved.add(num)
                    continue
                if num in uno.quiet and any(busy) or spi.moving and (spi.sink is not None or spi.exchange is not None) and num in spi_pins:
                    continue
                if diffs & mask or bool(ddr & mask) != (self.hub.mcu[key]["mode"] == "out"):
                    self._refresh_mcu_pin_states(uno, (num,))
        return listener

    def _refresh_mcu_pin_states(self, uno, pins=None) -> None:
        machine, chip = uno.machine, uno.chip
        if machine is None or not self.powered(uno.uid):
            return
        for num in chip.PINS if pins is None else pins:
            if num == MISO and uno.loader is not None and uno.loader.enabled:
                continue  # it answers the programmer
            info = machine.pin_info(num)
            duty, level = info["duty"], info["level"]
            if duty is not None and duty <= 0.0:
                duty, level = None, 0
            key = board_pin(uno.uid, num)
            self.hub.mcu_update(key, mode=info["mode"], level=level,
                                # The Uno's USB chip holds RX and TX high.
                                pull=info["mode"] == "pullup" or chip.UART_PINS is not None and num in chip.UART_PINS,
                                duty=duty, freq=info["freq"], pwm_value=info["pwm_value"])
            if num == chip.LIGHT_PIN:
                light = level * self.hub.mcu[key].get("strength", 1.0) if info["mode"] == "out" else 0
                uno.light.record(machine.cpu.cycles, light)

    def _read_pins(self, uno) -> None:
        """Give a chip that just started the levels that its pins already have. After that it hears of changes only."""
        self._refresh_mcu_pin_states(uno)
        for pin in uno.chip.PINS:
            uno.machine.set_external_input(pin, bool(self.hub.mcu_input_level(board_pin(uno.uid, pin))))

    def _on_hub_input(self, key: int | str | tuple, level: int) -> None:
        if (reader := self._readers.get(key)) is not None:
            reader.edge(level)
        uno = self.unos.get(self.board_of(key))
        if uno is None:
            return
        pin = native_pin(key)
        if pin == UNO_RESET:
            uno.reset_pin_low = not level
            self._update_reset_hold(uno)
            if self.board_keys[uno.uid] in ATTINYS:
                self._reset_chip(uno, not level)
        elif uno.loader is not None:
            if pin == SCK and self.powered(uno.uid):
                uno.loader.clock(int(bool(level)), int(bool(self.hub.mcu_input_level(board_pin(uno.uid, MOSI)))))
        elif isinstance(pin, int) and (machine := uno.machine) is not None and pin not in uno.quiet:
            level = level and all(lines.answer or pin != lines.pins[0] for lines in uno.i2c)
            if self._step != self.LINKED_STEP or machine.cpu is self._cpu:
                machine.set_external_input(pin, bool(level))
            else:  # The clocks of two Unos are up to one turn apart. A fixed delay keeps the time between edges exact.
                self.at_uno_cycle(uno.uid, self.cpu_cycles() + self.LINKED_STEP,
                                  lambda: machine.set_external_input(pin, bool(level)))

    # ── programming an ATtiny through an Uno ─────────────────────────────────
    def _reset_chip(self, uno, low) -> None:
        """A programmer reaches an ATtiny while its RESET is low, and the chip starts its new program when that goes up."""
        miso = board_pin(uno.uid, MISO)
        if low and uno.loader is None:
            uno.loader = ChipLoader(self.board_keys[uno.uid], uno.flash.ljust(uno.chip.FLASH_BYTES, b"\xff"),
                                    lambda bit: self.hub.mcu_update(miso, mode="out", level=bit, pull=False, duty=None,
                                                                    freq=None, pwm_value=None))
        elif low:
            uno.loader.start_over()
        elif uno.loader is not None:
            uno.loader.start_over()
            self.hub.mcu_update(miso, mode="in", level=0)
            self.post(lambda: self._start_chip(uno))

    def _start_chip(self, uno) -> None:
        if uno.reset_pin_low or uno.loader is None:
            return
        loader, uno.loader = uno.loader, None
        if loader.changed:
            self.set_flash(uno.uid, bytes(loader.flash))
            self.emit("programmed", board_id=uno.uid, flash=uno.flash)
        self._refresh_mcu_pin_states(uno)

    def set_flash(self, uid, flash: bytes) -> None:
        """Let an ATtiny hold this program, or none. The rest of a running circuit goes on."""
        uno = self.unos[uid]
        if not flash.strip(b"\xff"):
            self.unload_firmware(uid)
            return
        uno.flash = flash
        self._build_machine(uno, bytearray(flash.ljust(uno.chip.FLASH_BYTES, b"\xff")), keep_clock=True)
        self.running = any(map(self._executes, self.unos.values()))

    def program_chip(self, programmer, chip, flash: bytes) -> None:
        """Send a program over an Uno's USB to the ArduinoISP sketch there, which writes it into an ATtiny."""
        uno = self.unos.get(programmer)
        if uno is None or uno.machine is None or not self.runs(programmer):
            self.emit("chip_upload", board_id=chip, line="", problem="The programmer is not running.", done=False)
            return
        tell = lambda line="", problem="", done=False: self.emit("chip_upload", board_id=chip, line=line, problem=problem, done=done)
        # Bytes at another baud rate than the sketch's arrive as something else, so the sketch does not know them.
        in_step = lambda: abs(uno.machine.usart.baud / BAUD - 1) < .03
        uno.upload = Upload(self.board_keys[chip], self.unos[chip].chip.chip_name, flash,
                            lambda data: in_step() and self.feed_serial(data, programmer), tell)
        self._watch_upload(uno, uno.upload, tell)

    def _watch_upload(self, uno, upload, tell) -> None:
        """Give up when the sketch on the Uno does not answer a command within a second."""
        asked = upload.asked

        def look():
            if uno.upload is upload:
                if upload.asked == asked:
                    upload.silent()
                if not self._ended(uno, tell):
                    self._watch_upload(uno, upload, tell)
        self.at_uno_cycle(uno.uid, self.cpu_cycles() + self.freq, look)

    def _ended(self, uno, tell) -> bool:
        if not (uno.upload.done or uno.upload.failed):
            return False
        upload, uno.upload = uno.upload, None
        if upload.lost:
            self.post(lambda: self.reset(preserve_circuit=True, board_id=uno.uid))
        tell(problem=upload.failed, done=upload.done and not upload.failed)
        return True

    def drop_upload(self, uid) -> None:
        """End an upload in the middle. The sketch still waits for the rest of a command, and holds the chip in reset."""
        if (uno := self.unos.get(uid)) is not None and uno.upload is not None:
            uno.upload = None
            self.reset(preserve_circuit=True, board_id=uid)

    def _to_usb(self, uno, byte) -> None:
        """A byte that an Uno sends to the computer: for the Serial Monitor, or for the upload that has the port now."""
        if uno.upload is None:
            self.emit("serial_tx", byte=byte, board_id=uno.uid)
            return
        uno.upload.feed(bytes((byte,)))
        if uno.upload.done or uno.upload.failed:
            self._ended(uno, uno.upload.tell)

    def _on_timer_output(self, uno, timer, channel: str) -> None:
        output = timer.pin_a if channel == "a" else timer.pin_b
        if pins := TIMER_OUTPUT_PINS[uno.chip].get(output):
            self._refresh_mcu_pin_states(uno, pins)

    def feed_serial(self, data: bytes, board_id=None) -> None:
        uno = self.unos.get(self.uno_id if board_id is None else board_id)
        if uno is not None and uno.machine is not None and uno.machine.usart is not None:
            for b in data:
                uno.machine.usart.feed(b)

    @staticmethod
    def board_of(key):
        return key[0] if isinstance(key, tuple) else MCU

    def set_serial_lines(self, sends: dict, reads: dict) -> None:
        """Which hardware ports are wired to plain Uno pins, where a sketch may use SoftwareSerial.

        ``sends`` is {TX pin: the Uno that reads it}, ``reads`` is {RX pin: (port, baud rate, the Uno pins)}.
        """
        self._line_ends = sends
        self._readers = {key: old if (old := self._readers.get(key)) and old.wanted == wanted else LineReader(self, *wanted)
                         for key, wanted in reads.items()}

    def send_line(self, key, data: bytes, rate: float) -> None:
        """Let the Uno on this TX pin's wire see bytes that the hardware port sent."""
        uid = self._line_ends.get(key)
        uno = self.unos.get(uid)
        if uno is None or uno.machine is None or not self.powered(uid):
            return
        if (sender := self._senders.get(key)) is None or sender.uno != uid:
            sender = self._senders[key] = LineSender(self, key, uid)
        sender.send(data, rate)

    def at_uno_cycle(self, uid, cycle: float, fn) -> None:
        """Run ``fn`` at this time of an Uno's own clock. A restart of its sketch leaves it scheduled."""
        cpu = self.unos[uid].machine.cpu
        cpu.add_clock_event(_PartClockEvent(fn), max(1, round(cycle) - cpu.cycles))

    def _hang_up(self, uid=None) -> None:
        """Forget the bits on the way of the serial lines on this Uno's clock, or on every clock: their events are gone."""
        for sender in self._senders.values():
            if uid in (None, sender.uno):
                sender.waiting.clear()
                if self.hub.sending.get(sender.key) is sender:
                    del self.hub.sending[sender.key]
        for reader in self._readers.values():
            if uid in (None, reader.uno):
                reader.level, reader.bit = 1, None

    def cpu_cycles(self) -> int:
        if (cpu := self._cpu) is not None:  # parts and nets ask this at every change
            now, esp = cpu.cycles, self._esp_cycles
            return now if now > esp else esp
        now = self._esp_cycles
        for uno in self.unos.values():
            if (machine := uno.machine) is not None and (cycles := machine.cpu.cycles) > now:
                now = cycles
        return now

    def _restart_clock(self) -> None:
        if not self._esp_clocks:
            self._esp_cycles = 0

    def apply_esp_gpio(self, clock_ns: int, output: int, high: int, up: int, down: int, pwm: dict,
                       *, board_id=MCU) -> None:
        board = self.esp_boards.get(board_id)
        if board is None or not self.powered(board_id):
            return
        previous = self.cpu_cycles()
        cycles = clock_ns * self.freq // 1_000_000_000
        last, offset = self._esp_clocks.get(board_id, (cycles, previous - cycles))
        if cycles < last:
            offset = previous - cycles
        self._esp_clocks[board_id] = cycles, offset
        self._esp_cycles = max(self._esp_cycles, cycles + offset)
        for pin in board.gpio_pins:
            bit = 1 << pin
            mode = "out" if output & bit else "pullup" if up & bit else "pulldown" if down & bit else "in"
            duty, frequency = pwm.get(pin, (None, None))
            self.hub.mcu_update(board_pin(board_id, pin), mode=mode, level=int(bool(high & bit)), pull=mode == "pullup",
                                duty=duty, freq=frequency, pwm_value=round(duty * 255) if duty is not None else None)
        self._tick_parts(previous)

    def hold_esp(self, uid, down: bool) -> None:
        """The reset button of an ESP32 board. While it is down, the window holds the board's emulator."""
        (self.esp_held.add if down else self.esp_held.discard)(uid)

    def sample_esp(self, uid, state: tuple, pixels: dict, answer) -> bool:
        """What the emulator of an ESP32 says about its pins. ``answer`` gets what the circuit does to them.
        False while the answer to the one before is still to come."""
        self.apply_esp_gpio(*state, board_id=uid)
        for pin, data in pixels.items():
            self.esp_pixels(uid, pin, data)
        answer(self.esp_inputs(uid))
        return True

    def esp_contacts(self, board_id=MCU) -> tuple[bool, dict]:
        """Whether pins of an ESP32 can meet through a key or a switch, and {net: (its pins as bits, the level that it rests
        at without them, or 2 for none)} for each net on which some do now.

        A sketch sets a column of a keypad and reads the rows a microsecond later, long before the next sample. So the board
        answers such a read itself, see link.c."""
        hub, pins, meet, joined = self.hub, defaultdict(int), False, {}
        for pin in self.esp_boards[board_id].gpio_pins:
            if (nid := hub.term_net.get((MCU, board_pin(board_id, pin)))) is not None:
                net = hub.nets[nid]
                if net.rail_voltage is None and not net.grounded:
                    pins[nid] |= 1 << pin
        for part in self.parts.values():
            for a, b in closing(part):
                first, second = hub.term_net[part.id, a], hub.term_net[part.id, b]
                meet = meet or first in pins and second in pins
                if first == second and (bits := pins.get(first, 0)) & bits - 1 and first not in joined:
                    joined[first] = bits, self._rests_at(first)
        return meet, joined

    def _rests_at(self, nid) -> int:
        """The level that resistors to a supply and to ground give a net that nothing drives, or 2 without any."""
        pulls = [0.0, 0.0]
        for part in self.parts.values():
            if isinstance(part, ResistorPart) and not part.broken:
                ends = [self.hub.term_net[part.id, pin] for pin in part.terminals()]
                if nid in ends and (other := self.hub.nets[ends[ends[0] == nid]]).nid != nid:
                    if other.grounded:
                        pulls[0] += 1 / part.props["ohms"]
                    elif (other.rail_voltage or 0.0) > INPUT_HIGH_VOLTS:
                        pulls[1] += 1 / part.props["ohms"]
        return 2 if pulls[0] == pulls[1] else int(pulls[1] > pulls[0])

    def esp_inputs(self, board_id=MCU) -> tuple[int, int, tuple]:
        low, analog, mcu = 0, [], self.hub.mcu
        meet, joined = self.esp_contacts(board_id)
        high = int(meet) << self.esp_boards[board_id].contacts_pin
        listens = self.air is not None and self.air.join(board_id, joined.values())
        # What the board does to its own pins it knows better. It would come back too late, and count as another key.
        own = {nid: rest for nid, (bits, rest) in joined.items() if listens and any(
            bits >> pin & 1 and mcu[board_pin(board_id, pin)]["mode"] == "out" for pin in self.esp_boards[board_id].gpio_pins)}
        for pin in self.esp_boards[board_id].gpio_pins:
            key = board_pin(board_id, pin)
            net = self.hub.nets.get(self.hub.term_net.get((MCU, key)))
            if net is not None and not net.shorted and (len(net.members) > 1 or net.loose is not None):
                if net.nid in own:
                    high, low = high | (own[net.nid] == 1) << pin, low | (own[net.nid] == 0) << pin
                elif mcu[key]["mode"] != "out" and net.pwm is None:
                    level = self.hub.input_level(net)
                    if level:
                        high |= 1 << pin
                    if level == (net.loose is not None):  # low, or both for a loose pin: any pull outweighs that one
                        low |= 1 << pin
                millivolts = round(max(0.0, min(5.0, self.hub.pin_voltage(key))) * 1000)
                if millivolts:
                    analog.append((pin, millivolts))
        return high, low, tuple(analog)

    def reset_esp_circuit(self, board_id=MCU, *, preserve_parts=False) -> None:
        for pin in self.esp_boards[board_id].gpio_pins:
            self.hub.mcu_update(board_pin(board_id, pin), mode="in", level=0, pull=False,
                                duty=None, freq=None, pwm_value=None)
        if not preserve_parts:
            self._reset_parts()
        self._esp_clocks.pop(board_id, None)
        # Parts that keep moving through a board's restart need their clock to go on.
        if not preserve_parts and len(self.esp_boards) == 1 and not self._loaded():
            self._esp_cycles = 0
        self.hub.recompute_all()

    # ── interaction API (thread-safe via post) ───────────────────────────────
    def press(self, part_id: str, down: bool, key: str = "") -> None:
        """Push a button, or the key of a keypad, or let go."""
        def apply():
            part = self.parts.get(part_id)
            if part is not None:
                part.press(down, key)
        self.post(apply)

    def hold(self, part_id: str, held: bool, key: str = "") -> None:
        """Keep a button or a key down without a finger on it, or let it come up."""
        def apply():
            part = self.parts.get(part_id)
            if part is not None:
                part.hold(held, key)
        self.post(apply)

    def hold_reset_button(self, down: bool, board_id=None) -> None:
        """An Uno's RESET push button: the board stays in reset while it is held. The window holds an ESP32 board itself."""
        def apply():
            uno = self.unos.get(self.uno_id if board_id is None else board_id)
            if uno is not None:
                uno.reset_button_down = down
                self._update_reset_hold(uno)
        self.post(apply)

    def press_button(self, uid, name: str, down: bool) -> None:
        """A button of the board that its sketch reads, such as A or B of a micro:bit."""
        def apply():
            if (uno := self.unos.get(uid)) is not None and uno.machine is not None:
                uno.machine.press(name, down)
        self.post(apply)

    def board_lights(self, uid) -> tuple:
        """How brightly the lights of a micro:bit's display are lit, row by row."""
        uno = self.unos.get(uid)
        return uno.machine.lights() if uno is not None and uno.machine is not None and hasattr(uno.machine, "lights") else ()

    def _update_reset_hold(self, uno) -> None:
        held = uno.reset_pin_low or uno.reset_button_down
        if held and not uno.reset_held:
            self.post(lambda: self.reset(preserve_circuit=True, board_id=uno.uid))
        uno.reset_held = held

    @property
    def reset_held(self) -> bool:
        return any(uno.reset_held for uno in self.unos.values())

    def set_slider(self, part_id: str, prop: str, value) -> None:
        def apply():
            part = self.parts.get(part_id)
            if part is not None and hasattr(part, "set_" + prop):
                getattr(part, "set_" + prop)(value)
            elif part is not None:
                part.set_prop(prop, value)
                if isinstance(part, SUPPLIES):
                    self.refresh_power()
        self.post(apply)

    def change_part(self, uid, values: dict, *, control=False) -> None:
        """Give a part other properties. ``control`` turns a knob of it, which some parts take in their own way."""
        part = self.parts[uid]
        if control:
            for name, value in values.items():
                getattr(part, "set_" + name, partial(part.set_prop, name))(value)
        else:
            part.set_props(values)
        if isinstance(part, SUPPLIES):
            self.refresh_power()

    # ── run control ──────────────────────────────────────────────────────────
    def paced(self, speed: float, circuit_active: bool) -> None:  # noqa: B027
        """How fast the circuit is to run now, and whether it does. Its thread follows that by itself."""

    def close(self) -> None:  # noqa: B027
        """The window closes."""

    def start(self, boards=None) -> bool:
        """Let the Unos run, or only those in ``boards``. The others keep still while the circuit goes on."""
        for uid, uno in self.unos.items():
            uno.started = boards is None or uid in boards
        self.running = any(map(self._executes, self.unos.values()))
        if self.live and not self.running:
            self.hub.present()  # Pause stops everything at the same moment
        return self.running

    def stop(self) -> None:
        self.running = False

    @staticmethod
    def _part_events(uno) -> list:
        """What the parts have scheduled on this Uno's clock."""
        events = uno.machine.cpu._events if uno.machine else ()
        return sorted(event for event in events if isinstance(event[2], _PartClockEvent))

    @staticmethod
    def _restore_part_events(cpu, events) -> None:
        for when, _, event in events:
            cpu.add_clock_event(event, max(0, when - cpu.cycles))

    def reset(self, *, preserve_circuit: bool = False, board_id=None) -> None:
        """Restart every Uno, or the one named by ``board_id``."""
        if not preserve_circuit:
            self._reset_parts()
            self._restart_clock()
            self._hang_up()
        loaded = [uno for uno in self._loaded() if board_id is None or uno.uid == board_id]
        for uno in loaded:
            cpu = uno.machine.cpu
            part_events = self._part_events(uno) if preserve_circuit else []
            uno.machine.reset(preserve_clock=preserve_circuit)
            self._restore_part_events(cpu, part_events)
            uno.light.clear()
        if loaded:
            self.hub.recompute_all()
        for uno in loaded:
            self._read_pins(uno)
            self._wire_soft_i2c(uno)

    def run_slice(self, cycles: int, *, track_stress=True) -> int:
        """Advance the simulation by up to `cycles`. Returns cycles executed."""
        executed = 0
        while executed < cycles:
            self.take_input()
            unos = self._loaded()
            if not any(map(self._executes, unos)):
                break
            self._rewire_if_dirty()
            began = max(uno.machine.cpu.cycles for uno in unos)
            target = began + min(self.CHUNK, cycles - executed)
            part_cycles = self.cpu_cycles()
            for step in (*range(began + self._step, target, self._step), target):
                for uno in unos:
                    self._run_to(uno, step)
            # peripherals tick with the exact elapsed cycles
            for uno in unos:
                self._cpu = uno.machine.cpu
                for timer in uno.machine.timers:
                    timer.sync()
            self._cpu = None
            delta = max(uno.machine.cpu.cycles for uno in unos) - began
            executed += delta
            self._tick_parts(part_cycles)
            self._pass_spi()
            for uno in unos:
                if uno.moved:
                    moved, uno.moved = uno.moved, set()
                    self._refresh_mcu_pin_states(uno, moved)
            for uno in unos:
                spi, twi = uno.machine.spi, uno.machine.twi
                if spi.sent is not None:
                    self._note_sent(uno.uid, uno.chip.SPI_PINS["SCK"], uno.chip.SPI_PINS["MOSI"], spi.sent,
                                    lowest_first=spi.lowest_first)
                    spi.sent = None
                if twi is not None and twi.sent is not None:
                    self._note_sent(uno.uid, uno.chip.I2C_PINS["SCL"], uno.chip.I2C_PINS["SDA"], twi.sent)
                    twi.sent = None
                for lines in uno.i2c:
                    if lines.sent is not None:
                        self._note_sent(uno.uid, *reversed(lines.pins), lines.sent)
                        lines.sent = None
            if track_stress:
                self.advance_stress(delta / self.freq)
        return executed

    def _run_to(self, uno, target) -> None:
        """Bring one Uno to ``target``. Pending device pulses go on while it is held, stopped or asleep for good."""
        cpu = self._cpu = uno.machine.cpu
        try:
            if self._executes(uno) and not uno.reset_held and cpu.cycles < target:
                try:
                    cpu.run(target - cpu.cycles)
                except (IndexError, ValueError) as error:  # the sketch left its memory, such as by calling itself without end
                    self._cpu = None
                    self.reset(preserve_circuit=True, board_id=uno.uid)
                    reason = f"{error} The board started again." if isinstance(error, Lockup) else \
                        "The sketch ran out of memory, so the board started again."
                    self.emit("reset", reason=reason, board_id=uno.uid)
            if cpu.cycles < target:
                self._pass_cycles(cpu, target - cpu.cycles)
        finally:
            self._cpu = None

    @staticmethod
    def _pass_cycles(cpu, cycles):
        """Move time and pending device pulses on without executing the sketch."""
        end = cpu.cycles + cycles
        while cpu._events and cpu._events[0][0] <= end:
            when, _, event = heappop(cpu._events)
            cpu.cycles = max(cpu.cycles, when)
            event()
        cpu.cycles = end

    def run_idle(self, seconds) -> None:
        """Keep the rest of the circuit moving while no board can run, such as after the Uno burns out."""
        if any(self.powered(uid) for uid in self.esp_boards.keys() - self.esp_held):
            return  # its GPIO samples already advance the circuit
        left = int(seconds * self.freq)
        while left > 0:  # in looks as short as with a board, or a circuit would do something else on a slow computer
            cycles = min(left, self.LONGEST_LOOK - self.cpu_cycles() % self.LONGEST_LOOK)
            left -= cycles
            self._pass_idle(cycles)

    def _pass_idle(self, cycles) -> None:
        previous = self.cpu_cycles()
        if not (unos := self._loaded()):
            self._esp_cycles += cycles
        target = max((uno.machine.cpu.cycles for uno in unos), default=0) + cycles
        for uno in unos:
            self._pass_cycles(uno.machine.cpu, target - uno.machine.cpu.cycles)
            for timer in uno.machine.timers:
                timer.sync()
        self._tick_parts(previous)

    def _tick_parts(self, previous):
        """Bring the circuit from the last look to now: first what moves by itself, in order, and then everything that looks at it."""
        self._ticking = True
        try:
            self._move_on(previous)
        finally:
            self._ticking = False

    def _move_on(self, previous):
        cycles = self.cpu_cycles()
        self._swing((cycles - previous) / self.freq, cycles)
        self.hub.reach()
        self._advance_power()
        if not 0 <= cycles - self._drifted < DRIFT_STEP:
            self._drifted = cycles
            self.hub.drift()
        dt = (cycles - previous) / self.freq
        ticks = [(tick, dt) for tick in self._part_ticks.values()] if dt > 0 else []
        self._calm_seconds += max(0.0, dt)
        if self._calm_ticks and self._calm_seconds >= CALM_STEP:
            ticks += [(tick, self._calm_seconds) for tick in self._calm_ticks.values()]
            self._calm_seconds = 0.0
        for tick, passed in ticks:
            try:
                tick(passed, cycles)
            except Exception:
                pass
        self.hub.charge()

    def _swing(self, seconds, cycles) -> None:
        """Let the alternating supplies go through the steps of this time, all of them in turn."""
        steps = [step for supply in self._alternating.values() for step in supply.due(seconds, cycles)] if seconds > 0 else []
        if len(self._alternating) > 1:
            steps.sort(key=itemgetter(0))
        try:
            for moment, step in steps:
                self.hub.moment = moment
                try:
                    step()
                except Exception:  # as below, one part cannot stop the rest
                    pass
        finally:
            self.hub.moment = None

    def _rewire_if_dirty(self) -> None:
        if self._wiring_dirty:
            self._wiring_dirty = False
            self._rewire_i2c()
            signals = [{self.hub.term_net.get((MCU, board_pin(uid, pin))) for pin in uno.chip.PINS}
                       for uid, uno in self.unos.items()]
            self._step = self.LINKED_STEP if len(set().union(*signals)) < sum(map(len, signals)) else self.CHUNK

    def run_realtime(self, seconds: float, speed: float = 1.0) -> None:
        """Wall-paced run (used by tests and by the GUI's engine thread)."""
        target_cycles = int(seconds * self.freq * speed)
        deadline = time.monotonic() + seconds * speed
        remaining = target_cycles
        while remaining > 0 and self.running:
            wall_left = deadline - time.monotonic()
            if wall_left <= 0:
                break
            chunk = min(int(self.freq * 0.002 * speed), remaining)
            done = self.run_slice(chunk)
            remaining -= done

    # ── persistence ──────────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        return {
            "parts": [self.parts[pid].serialize() for pid in self.part_order
                      if pid in self.parts],
            "wires": [list(w) for w in self.wires],
            "firmware": self.firmware_path,
        }

    def restore(self, data: dict) -> None:
        from .parts import create_part
        for p_data in data.get("parts", []):
            part = create_part(p_data.get("kind", ""), f"p{len(self.parts):04d}",
                               p_data.get("props"))
            if part is not None:
                self.add_part(part)
        self.set_wires([tuple(w) for w in data.get("wires", [])])


class Pace:
    """Keeps an engine at the pace of the clock, in slices that are short enough for whoever waits for it."""

    CATCH_UP = 0.1  # seconds that it makes up for after it waited for the window; it drops the rest
    MAX_SLICE = 60_000

    def __init__(self, engine: SimulatorEngine, work: float, rest: float = 0.0):
        self.engine, self.work, self.rest = engine, work, rest  # seconds of simulating, and of the pause after it while the engine is behind
        self.behind = 0.0  # seconds that the circuit still has to catch up
        self._last = self._rested = time.monotonic()
        self._budget, self._speed, self._limit = 0.0, None, self.MAX_SLICE
        self._idle = work  # seconds of a circuit without a running board that one slice may simulate

    def skip(self) -> None:
        """Time passed that is none of this engine's."""
        self._last, self._budget, self.behind = time.monotonic(), 0.0, 0.0

    def slice(self, speed: float, circuit_active: bool) -> float:
        """Simulate what is due, but no more than one slice. Returns the seconds until the next one."""
        engine, now = self.engine, time.monotonic()
        dt, self._last = min(self.CATCH_UP, now - self._last), now
        delay = 0.001
        if engine.running:
            if speed != self._speed:
                self._speed, self._budget = speed, 0.0
            rate = engine.freq * speed
            minimum = min(self.MAX_SLICE, max(1, int(rate / 1000)))
            self._budget = min(self._budget + dt * rate, self.CATCH_UP * rate)
            if self._budget >= minimum:
                cycles = int(min(self._budget, self._limit))
                self._budget -= max(cycles, engine.run_slice(cycles, track_stress=False))
                self.behind = self._budget / rate
                done = time.monotonic()
                # Circuits differ a lot in work per cycle, so the next slice follows this one's time.
                self._limit = max(engine.CHUNK, min(self.MAX_SLICE, int(cycles * self.work / max(done - now, 1e-6))))
                delay = self.rest if done - self._rested >= self.work else 0.0
            elif rate > 0:
                delay = min(0.005, (minimum - self._budget) / rate)
        else:
            self._budget = self.behind = 0.0
            engine.take_input()
            delay = 0.005
            if circuit_active:
                step = min(dt * speed, self._idle)
                if step < dt * speed:
                    delay = self.rest
                engine.run_idle(step)
                self._idle = max(.0005, min(self.CATCH_UP, step * self.work / max(time.monotonic() - now, 1e-6)))
        if circuit_active:
            engine.advance_stress(dt * (speed if engine.uno_id is not None else 1.0))
        if delay:
            self._rested = time.monotonic() + delay
        return delay


class EngineThread:
    """GUI-side worker: owns the engine and paces it to wall time. It rests while the circuit runs in a process of its own.

    `lock` is an RLock the GUI takes around every engine mutation or read so
    the worker never runs a slice on half-edited state (parts, wires, firmware).
    """

    WORK = 0.01  # seconds of simulating between two pauses while the engine is behind
    # A real pause, because the window needs Python's lock many times for each frame
    # and gets it only while this thread rests. Without one, Windows draws less than half as often.
    REST = 0.001
    TURN = 0.0003  # seconds after which Python passes its lock to a waiting thread; its own 5 ms cost the window most of its pictures

    def __init__(self, engine: SimulatorEngine, speed: float = 1.0):
        self.engine = engine
        self._speed, self._circuit_active = speed, False
        engine.paced(speed, False)
        self._pace = Pace(engine, self.WORK, self.REST)
        self.lock = threading.RLock()
        self._stop = False
        self._thread = None

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, speed: float) -> None:
        self._speed = speed
        self.engine.paced(speed, self._circuit_active)

    @property
    def circuit_active(self) -> bool:
        return self._circuit_active

    @circuit_active.setter
    def circuit_active(self, active: bool) -> None:
        self._circuit_active = active
        self.engine.paced(self._speed, active)

    @property
    def behind(self) -> float:
        """Seconds that the circuit still has to catch up. In a process of its own it waits for nobody."""
        return 0.0 if self.engine.away else self._pace.behind

    def start(self) -> None:
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="sim-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self.engine.stop()
        thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.5)

    def _run(self) -> None:
        sys.setswitchinterval(self.TURN)
        if hasattr(os, "sched_setaffinity"):
            try:
                os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
            except OSError:
                pass
        # Yield between bounded slices so the GUI can draw and apply input.
        while not self._stop:
            if self.engine.away:
                self._pace.skip()
                time.sleep(.02)
                continue
            with self.lock:
                delay = .001 if self.engine.away else self._pace.slice(self._speed, self._circuit_active)
            time.sleep(delay)
