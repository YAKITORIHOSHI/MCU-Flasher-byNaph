"""The 5 V rail behind a board's USB plug, with less voltage once the parts ask for more than it can give.

An ESP32 board's plug holds 5 V up to 2 A. The Uno's plug carries .5 A for as long as it takes. Its fuse needs seconds
to trip, so a servo's short starting peak passes and only costs some voltage along the way.

Currents and thresholds come from the parts' datasheets. README.md lists the sources.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .dc_load import LED_DROP, DCLoad, diode_resistance, diodes
from .pinhub import MCU, RAIL_VOLTS, board_pin, native_pin
from .power import BOARD_AMPS, SERVO_KINDS, USB_AMPS, USB_VOLTS, usb_amps

UNDERVOLT = 4.75  # the lowest voltage a USB port should deliver
DIP_VOLTS = 4.4  # a dip that stays above this and ends within DIP_SECONDS is normal on an Uno
DIP_SECONDS = .1
FULL_VOLTS = 4.96  # reads as 5 V, so a resting circuit keeps its LEDs at full brightness
# The Uno's USB path: estimated resistance of its fuse, transistor and cable, and the current a port's switch allows.
UNO_OHMS = .5
UNO_PEAK_AMPS = 1.0
# The fuse trips once its heat reaches 1. The time constant fits the MF-MSMF050 datasheet: .15 s at 8 A, never at .5 A.
FUSE_SECONDS = 38.0
FUSE_RESET = .85  # estimate: it conducts again after about 6 s
WARNING_SECONDS = 1.5  # keeps the warning readable, since one dip lasts only some hundredths of a second
STEP = .002
LAMP_STEPS = 10  # LEDs draw little, so their total is measured once per this many steps
REGULATOR_DROP = {"uno": 0.0}  # the Uno's 3.3 V regulator needs next to nothing above its output
ESP_DROP = 1.1  # AMS1117-3.3 on the ESP32 boards
RESET_VOLTS = {"uno": 2.7}  # ATmega328P brown-out level with the Uno's fuse setting
ESP_RESET_VDD = 2.43  # ESP32 brown-out level 0
RESTART_SECONDS = {"uno": .1}  # how long the supply must hold before the board boots again
ESP_RESTART_SECONDS = .5


def logic_volts(key, volts):
    """What the board's 3.3 V regulator still delivers from its 5 V rail."""
    return max(0.0, min(3.3, volts - REGULATOR_DROP.get(key, ESP_DROP)))


def led_drive(volts, nominal):
    """LED current at a sagging voltage, relative to the same circuit at its full voltage."""
    return max(0.0, min(1.0, (volts - LED_DROP) / (nominal - LED_DROP)))


@dataclass
class UsbReading:
    volts: float = USB_VOLTS
    amps: float = 0.0
    lowest: float = USB_VOLTS  # the worst values of the current warning
    demand: float = 0.0
    warning: float = 0.0  # seconds the undervolt warning still shows
    resets: int = 0
    tripped: bool = False  # the Uno's fuse is open

    def alert(self, limit, peak):
        most = f"{limit:g} A, or {peak:g} A for a moment" if peak > limit else f"{limit:g} A at most"
        detail = (f"The parts on this board's USB power ask for {self.demand:.1f} A, and USB gives {most}. "
                  f"The 5 V rail fell to {self.lowest:.1f} V.")
        if self.tripped:
            detail += " The Uno's USB fuse got hot and cut the power until it cools."
        elif self.resets:
            detail += " The board restarted because its voltage got too low."
        return ("Undervolt · use an external supply",
                f"{detail} Power the servos from a DC power supply and join its GND to the board's GND.", False)


def _drive(net, hub):
    """How strongly a net is driven high (0 to 1), and by which board or rail."""
    if net.shorted or net.passive:
        return None
    level = net.pwm[0] if net.pwm is not None else net.level
    if level is None:
        return None
    if level:
        for kind, key in net.members:
            if kind == MCU and hub.mcu[key]["mode"] == "out":
                return level, net, key[0] if isinstance(key, tuple) else MCU, native_pin(key) in RAIL_VOLTS
    return level, net, None, False


class Fuse:
    """The Uno's resettable USB fuse: it heats up with the current and cuts the power while it is too hot."""

    def __init__(self):
        self.heat, self.tripped = 0.0, False

    def step(self, amps, seconds):
        self.heat += ((amps / USB_AMPS["uno"]) ** 2 - self.heat) * seconds / FUSE_SECONDS
        if self.heat >= 1:
            self.tripped = True
        elif self.heat < FUSE_RESET:
            self.tripped = False


class UsbRail:
    """Everything one USB plug feeds. Boards that share a 5 V net pool their plugs, each with its own limit."""

    def __init__(self, engine, uids, positive, ground):
        self.engine, self.uids = engine, uids
        self.ground = ground
        self.fuses = {uid: Fuse() for uid in uids if engine.board_keys[uid] == "uno"}
        self.stiff_amps = sum(usb_amps(engine.board_keys[uid]) for uid in uids if uid not in self.fuses)
        self.limit = self.stiff_amps + len(self.fuses) * USB_AMPS["uno"]
        self.peak = self.stiff_amps + len(self.fuses) * UNO_PEAK_AMPS
        self._low_time = 0.0
        self.volts = USB_VOLTS
        self.reading = UsbReading()
        self.boards = {uid: engine.board_keys[uid] for uid in uids}
        hub, nets = engine.hub, engine.hub.term_net
        five, three = {positive}, set()
        inputs = {uid: "5V" for uid in uids}
        grown = True
        while grown:  # boards fed through another board's header
            grown = False
            for uid, key in self.boards.items():
                net = nets.get((MCU, board_pin(uid, "3V3")))
                if inputs[uid] == "5V" and net is not None and net not in three:
                    three.add(net)
            for uid, state in engine.board_power.items():
                if uid in self.boards or state.supply_id or state.source not in ("5V", "3V3") or state.excess:
                    continue
                source = nets.get((MCU, board_pin(uid, state.source)))
                if source in (five if state.source == "5V" else three) and nets.get(
                        (MCU, board_pin(uid, "GND"))) == ground:
                    self.boards[uid] = engine.board_keys[uid]
                    inputs[uid] = state.source
                    grown = True
        self.inputs = inputs
        rails = (five | three) - {ground}
        parts = engine.parts.values()
        self.servos = [part for part in parts if part.KIND in SERVO_KINDS and ground != positive
                       and nets.get((part.id, "GND")) == ground and nets.get((part.id, "VCC")) in rails]
        self._lamps = [part for part in parts if diodes(part)]
        self._fixed = 0.0  # current through resistors and LEDs wired straight across a rail
        for net in rails:
            solved = DCLoad(None, parts, nets, rail=(net, ground))._solve(USB_VOLTS if net in five else 3.3)
            self._fixed += solved[0] if solved else 0.0
        self._rails, self._hub = rails, hub
        self._lamp_amps, self._lamp_age = 0.0, 0
        self.measure_lamps()

    def measure_lamps(self):
        """Add up the LEDs that this rail lights through a pin."""
        hub, total = self._hub, 0.0
        for part in self._lamps:
            if part.broken:
                continue
            for anode, cathode in diodes(part):
                high = self._nearest(hub, (part.id, anode))
                low = self._nearest(hub, (part.id, cathode))
                if high is None or low is None:
                    continue
                (level, net, uid, on_rail), ohms = high
                (sink, sink_net, _, _), more = low
                if uid not in self.boards or level <= sink or (net.nid in self._rails and sink_net.nid == self.ground):
                    continue
                volts = net.rail_voltage if on_rail else 5.0 if self.boards[uid] == "uno" else 3.3
                nominal = USB_VOLTS if volts and volts > 3.3 else 3.3
                total += (level - sink) * (nominal - LED_DROP) / (diode_resistance(part) + ohms + more)
        self._lamp_amps, self._lamp_age = total, 0

    @staticmethod
    def _nearest(hub, terminal):
        found = None
        for net, resistors in hub.resistor_path(terminal):
            if (drive := _drive(net, hub)) is not None:
                ohms = sum(part.resistance for part in resistors)
                if found is None or ohms < found[1]:
                    found = drive, ohms
        return found

    def demand(self, volts):
        boards = sum(BOARD_AMPS[key] for uid, key in self.boards.items() if uid not in self.engine.browned_out)
        return ((boards + self._fixed) * volts / USB_VOLTS + self._lamp_amps * led_drive(volts, USB_VOLTS)
                + sum(servo.load_amps(volts) for servo in self.servos))

    def _fuse_amps(self, volts):
        """What one Uno's plug delivers while the rail is at this voltage."""
        return min(UNO_PEAK_AMPS, (USB_VOLTS - volts) / UNO_OHMS)

    def solve(self):
        """The voltage at which the plugs deliver what the parts draw, that current, and what they want at 5 V."""
        wanted = self.demand(USB_VOLTS)
        if wanted <= self.stiff_amps:
            return USB_VOLTS, wanted, wanted
        closed = sum(not fuse.tripped for fuse in self.fuses.values())
        if closed:
            volts, amps = USB_VOLTS, wanted
            for _ in range(3):  # settles at once while no plug is at its limit
                volts = max(0.0, USB_VOLTS - (amps - self.stiff_amps) * UNO_OHMS / closed)
                amps = self.demand(volts)
            if amps - self.stiff_amps < closed * UNO_PEAK_AMPS and volts > DIP_VOLTS:
                return volts, amps, wanted
        low, high = 0.0, USB_VOLTS
        for _ in range(10):
            volts = (low + high) / 2
            if self.demand(volts) > self.stiff_amps + closed * self._fuse_amps(volts):
                high = volts
            else:
                low = volts
        return low, self.stiff_amps + closed * self._fuse_amps(low), wanted

    def step(self, seconds):
        self._lamp_age += 1
        if self._lamp_age >= LAMP_STEPS:
            self.measure_lamps()
        for servo in self.servos:
            servo.follow_command()
        volts, amps, wanted = self.solve()
        shown = USB_VOLTS if volts >= FULL_VOLTS else volts
        if abs(shown - self.volts) >= .03 or shown == USB_VOLTS:
            self.volts = shown
        for fuse in self.fuses.values():
            fuse.step(0.0 if fuse.tripped else self._fuse_amps(volts), seconds)
        for servo in self.servos:
            servo.run_motor(self.volts, seconds)
        reading = self.reading
        blend = min(1.0, seconds / .25)
        reading.volts += (volts - reading.volts) * blend
        reading.amps += (amps - reading.amps) * blend
        self._low_time = self._low_time + seconds if volts < UNDERVOLT else 0.0
        # A plug without a stiff supply behind it always dips a little when one servo starts.
        if self._low_time and (self.stiff_amps or volts < DIP_VOLTS or self._low_time >= DIP_SECONDS):
            if not reading.warning:
                reading.lowest, reading.demand, reading.resets = volts, wanted, 0
            reading.tripped = any(fuse.tripped for fuse in self.fuses.values())
            reading.lowest = min(reading.lowest, volts)
            reading.demand = max(reading.demand, wanted)
            reading.warning = WARNING_SECONDS
        else:
            reading.warning = max(0.0, reading.warning - seconds)

    def clear(self):
        """Back to a rested supply with a cold fuse."""
        self.volts, self.reading, self._low_time = USB_VOLTS, UsbReading(), 0.0
        self.fuses = {uid: Fuse() for uid in self.fuses}

    def alert(self):
        return self.reading.alert(self.limit, self.peak)

    def reset_volts(self, uid):
        key = self.boards[uid]
        return RESET_VOLTS.get(key, ESP_RESET_VDD + ESP_DROP)


def usb_rails(engine, usb_boards):
    """Group the USB-powered boards by the 5 V net they feed."""
    nets = engine.hub.term_net
    groups = defaultdict(list)
    for uid in usb_boards:
        state = engine.board_power.get(uid)
        if state is None or state.source != "USB":
            continue
        pair = nets.get((MCU, board_pin(uid, "5V"))), nets.get((MCU, board_pin(uid, "GND")))
        # A supply or a regulator tied to the same net carries the load itself.
        owners = engine.power_rails.get(pair, {}).values()
        if None in pair or pair[0] == pair[1] or any(owner is not None for sources in owners for owner in sources):
            continue
        groups[pair].append(uid)
    return [UsbRail(engine, tuple(uids), *pair) for pair, uids in groups.items()]
