"""Electrical stress estimates for the simulator's idealized loads and rails."""

import math
from dataclasses import dataclass

from .boards import CHIP_BOARDS
from .parts.base import PoweredPart
from .parts.capacitors import CAPACITORS
from .parts.diodes import DiodePart
from .parts.analog import AmplifierIC, OptocouplerIC, Regulator, Warms
from .parts.batteries import BatteryPart, DrainingBattery, LOW
from .parts.basic import RESISTIVE_SENSORS, BuzzerPart, SlideSwitchPart
from .parts.instruments import OscilloscopePart
from .parts.integrated import ACSupply, LogicIC
from .parts.motors import MotorPart, RelayPart
from .parts.transistors import NmosPart, Transistor
from .pinhub import MCU, board_pin, native_pin
from .power import ATTINYS, MICROBITS, input_label, input_limits, usb_amps


PIN_AMPS = .04  # the ATmega328P's and ESP32's absolute maximum for one pin
BURNING = "Burning · "  # begins the title of a warning above the damage limit
SPIKE = .02  # of the time: what is shorter does not wear a transistor out by its voltage
WEAK_PIN_AMPS = .015  # the nRF52833's, which the micro:bit has
CHIP_AMPS = .2  # what all pins of an ATmega328P or an ATtiny may give or take together
SIGNAL_BREAKS = 7.0  # volts from an output. A pin's own limit is lower, but an output gives too little current to break it at once
LOW_BATTERY = "Low battery"
PIN_SHORT_AMPS = .2  # estimate: what a pin's own transistor lets through into a short circuit


@dataclass(frozen=True)
class Stress:
    title: str
    terminal: str
    reading: float
    warning: float
    limit: float
    unit: str

    @property
    def severity(self):
        return self.reading / self.limit

    def alert(self, broken=False):
        if self.title == LOW_BATTERY:  # nothing breaks by it
            left = f"{100 - self.reading:.0f} % left" if self.reading < 100 else "empty"
            return f"{self.title} · {left}", "It gives less voltage and current. Right-click it for new batteries, or set its charge.", False
        title = "Damaged" if broken else self.title
        if not broken and self.reading > self.limit + 1e-6:
            title = BURNING + title
        message = (f"{self.terminal} measured {self.reading:.3g} {self.unit}. "
                   f"Warning above {self.warning:g} {self.unit}. Damage above {self.limit:g} {self.unit}.")
        if broken:
            message = f"{self.title}. {message} Correct the circuit and press Reset."
        return title, message, broken


def pin_name(key, pin) -> str:
    """What is printed beside this pin of a board."""
    avr = CHIP_BOARDS.get(key)
    return avr.PINS[pin].name if key in ATTINYS else f"D{pin}" if avr else f"GPIO{pin}"


def stress_readings(engine):
    hub = engine.hub
    known_rails = {pair: next(iter(values)) for pair, values in engine.power_rails.items()
                   if len(values) == 1 and pair[0] != pair[1]}
    alternating = {(hub.term_net[(part.id, "V~")], hub.term_net[(part.id, "GND")]): (
                       max(part.levels), min(part.levels))
                   for part in engine.parts.values() if isinstance(part, ACSupply) and part.peak}

    readings = {}

    def record(uid, title, terminal, value, warning, limit, unit):
        if value <= warning + 1e-6:
            return
        sample = Stress(title, terminal, value, warning, limit, unit)
        previous = readings.get(uid)
        if previous is None or sample.severity > previous.severity:
            readings[uid] = sample

    def rail(positive, ground):
        """The voltage between two nets, as (highest, lowest)."""
        if (ends := alternating.get((positive, ground))) is not None:
            return ends
        if (ends := alternating.get((ground, positive))) is not None:
            return -ends[1], -ends[0]
        volts = known_rails.get((positive, ground), -known_rails.get((ground, positive), 0.0))
        return volts, volts

    def check_voltage(uid, terminal, volts, warning, limit):
        highest, lowest = volts
        record(uid, "Reverse polarity", terminal, -lowest, .1, .5, "V reverse")
        record(uid, "Overvoltage", terminal, highest, warning, limit, "V")

    def driven(end, ground) -> float:
        """The volts at which an output or a supply holds this pin by itself. What comes through a resistor brings too little
        current to harm an input, whose own diodes lead it away."""
        net, ground = hub.nets.get(hub.term_net.get(end)), hub.nets.get(ground)
        if net is None or ground is None or net.source is None or net.passive or net.loose is not None or net.ref != ground.ref:
            return 0.0
        return net.high if net.pwm is not None else net.source

    def short_amps(positive, sources):
        supplies = (engine.parts.get(uid) for uid in sources)
        usb = max((usb_amps(key) for uid, key in engine.board_keys.items() if positive in (
            hub.term_net.get((MCU, board_pin(uid, "5V"))), hub.term_net.get((MCU, board_pin(uid, "3V3"))))), default=0.0)
        return max((supply.most_amps if supply is not None else usb for supply in supplies), default=0.0)

    def feeding_pins(branch):
        """A pin of a board that has to feed a motor, a coil or a filament by itself."""
        amps = branch.mean(lambda volts, amps: abs(amps)) * 1000
        for net in (branch.a, branch.b):
            for kind, key in net.ends:
                if kind == MCU and isinstance(native_pin(key), int) and hub.mcu[key]["mode"] == "out":
                    board = engine.board_of(key)
                    record(board, "Overcurrent", pin_name(engine.board_keys[board], native_pin(key)), amps, PIN_AMPS * 1000, PIN_AMPS * 1000, "mA")

    for part in engine.parts.values():
        if part.broken:
            continue
        uid = part.id
        nets = hub.term_net
        for reading in part.strain(engine):
            record(uid, *reading)
        for branch in hub.part_branches.get(uid, ()) if part.HUNGRY else ():
            if not part.TOGETHER or branch.index == 0:  # the wire of a transformer's primary, and not its other paths
                feeding_pins(branch)
        if part.KIND == "resistor":
            for branch in hub.part_branches.get(uid, ()):
                record(uid, "Overheating", "Resistor", branch.means[2],
                       .8 * part.props["watts"], part.props["watts"], "W")
        elif isinstance(part, RESISTIVE_SENSORS):
            for branch in hub.part_branches.get(uid, ()):
                record(uid, "Overheating", "Sensor", branch.means[2] * 1000,
                       800 * part.WATTS, 1000 * part.WATTS, "mW")
        elif isinstance(part, MotorPart):
            for branch in hub.part_branches.get(uid, ()):
                record(uid, "Overvoltage", "Motor", abs(branch.means[0]), part.WARN_VOLTS, part.MOST_VOLTS, "V")
                feeding_pins(branch)
        elif part.KIND in ("led", "rgbled", "seven-segment"):
            most = part.props.get("most_ma", 20)
            for branch in hub.part_branches.get(uid, ()):
                pin = next(pin for pin in branch.pins if pin in part.LIGHTS)
                name = part.LABEL if part.KIND == "led" else f"{pin} channel" if part.KIND == "rgbled" else f"Segment {pin}"
                record(uid, "Overcurrent", name, branch.means[1] * 1000, most, 1.5 * most, "mA")
                record(uid, "Peak overcurrent", name, branch.peak(lambda volts, amps: amps) * 1000, 6 * most, 8 * most, "mA")
                record(uid, "Reverse voltage", name, branch.peak(lambda volts, amps: -volts), 4, 5, "V")
        elif isinstance(part, DiodePart):
            watts = 0.0
            for branch in hub.part_branches.get(uid, ()):
                if part.REVERSE_VOLTS is None:
                    watts += branch.means[2]
                else:
                    record(uid, "Overcurrent", "Diode", branch.means[1] * 1000,
                           part.RATED_AMPS * 1000, part.RATED_AMPS * 1500, "mA")
                    record(uid, "Reverse voltage", "Diode", branch.peak(lambda volts, amps: -volts),
                           .9 * part.REVERSE_VOLTS, part.REVERSE_VOLTS, "V")
            if watts:
                record(uid, "Overheating", "Diode", watts, .8 * part.RATED_WATTS, part.RATED_WATTS, "W")
        elif isinstance(part, CAPACITORS):
            rating = float(part.props["rating"])
            record(uid, "Overvoltage", "Capacitor", part.volts if part.POLARIZED else abs(part.volts), rating, 1.15 * rating, "V")
            if part.POLARIZED:
                record(uid, "Reverse polarity", "Capacitor", -part.volts, .5, 1.5, "V reverse")
        elif isinstance(part, OscilloscopePart):
            for pin in part.CHANNELS:
                record(uid, "Overvoltage", f"Input {pin}", max(map(abs, rail(nets[uid, pin], nets[uid, "GND"]))),
                       .8 * part.MOST_VOLTS, part.MOST_VOLTS, "V")
        elif isinstance(part, BatteryPart):
            amps = part.amps
            record(uid, "Overcurrent", "Battery", amps, part.WARN_AMPS, part.MOST_AMPS, "A")
            record(uid, "Charging", "Battery", -amps, .2 * part.MOST_CHARGE, part.MOST_CHARGE, "A backward")
            if isinstance(part, DrainingBattery) and part.props["charged"] <= LOW and part.is_on:
                readings.setdefault(uid, Stress(LOW_BATTERY, "Battery", 100 - part.props["charged"], 100 - LOW, math.inf, "% used"))
        elif isinstance(part, Transistor):
            path, name = part.path(), part.LABEL.split(" ")[0]
            if path is not None:
                record(uid, "Overcurrent", name, path.means[1], getattr(part, "WARN_AMPS", part.MOST_AMPS), part.MOST_AMPS, "A")
                # The short spike of a coil that it switches off only counts by its heat, which is among its watts.
                record(uid, "Overvoltage", name, path.peak(lambda volts, amps: volts, SPIKE), .9 * part.MOST_VOLTS, part.MOST_VOLTS, "V")
            if isinstance(part, Warms):
                record(uid, "Overheating", name, part.celsius, 100.0, 400.0, "°C")
            else:
                record(uid, "Overheating", name, part.watts, .8 * part.MOST_WATTS, part.MOST_WATTS, "W")
            for branch in hub.part_branches.get(uid, ()):
                if branch.index == 0 and isinstance(part, NmosPart):
                    record(uid, "Gate voltage", name, branch.peak(lambda volts, amps: abs(volts)), .9 * part.MOST_GATE_VOLTS, part.MOST_GATE_VOLTS, "V")
                elif branch.index == 0 and not isinstance(part, Warms):
                    record(uid, "Base current", name, branch.means[1] * 1000, 80, 150, "mA")
        elif isinstance(part, OptocouplerIC):
            for branch in hub.part_branches.get(uid, ()):
                name = ("LED", "Transistor")[branch.index]
                record(uid, "Overcurrent", name, branch.means[1] * 1000, 40, 60, "mA")
                worst = (3.0, 6.0) if branch.index == 0 else (25.0, 30.0)
                record(uid, *(("Reverse voltage", name, branch.peak(lambda volts, amps: -volts)) if branch.index == 0 else
                              ("Overvoltage", name, branch.peak(lambda volts, amps: volts))), *worst, "V")
        elif isinstance(part, (PoweredPart, LogicIC)):
            if isinstance(part, Regulator):
                record(uid, "Overheating", "Regulator", part.celsius, 100.0, 400.0, "°C")
            elif part.KIND.startswith("ic-") and (most := part.MODEL.most_amps):
                for pin, role in part.terminals().items():
                    if part.pin_drive(pin)[0] is not None:
                        record(uid, "Overcurrent", role["label"], abs(hub.net_amps(hub.nets[nets[uid, pin]])), most, 2 * most, "A")
                for branch in hub.part_branches.get(uid, ()):
                    if branch.index in part.switches:
                        legs = part.terminals()
                        record(uid, "Overcurrent", next(legs[pin]["label"] for pin in branch.pins if pin in legs),
                               branch.means[1], most, (2 if part.INNER else 3) * most, "A")
            elif isinstance(part, RelayPart):
                for name in part.names:
                    record(uid, "Overcurrent", f"Contact COM{name}", abs(engine.measure().edge((uid, f"COM{name}")).mean()),
                           part.MOST_AMPS, 1.5 * part.MOST_AMPS, "A")
            ground = nets.get((uid, "GND"))
            if isinstance(part, PoweredPart):
                most, burns, label = part.SUPPLY_MAX, part.SUPPLY_BURNS or part.SUPPLY_MAX, "VCC"
                takes = (max(most, getattr(part, "INPUT_MAX", 0.0)),) * 2
            else:
                model, volts = part.MODEL, part.supply_volts
                most, burns, label = model.supply_range[1], model.burns, model.supply
                # A diode leads from each input to the supply, unless the chip is made for signals above it.
                takes = model.takes or (volts + .5 if volts >= model.supply_range[0] else burns, burns)
            check_voltage(uid, label, (part.supply_volts,) * 2 if isinstance(part, AmplifierIC) else rail(nets.get((uid, "VCC")), ground), getattr(part, "SUPPLY_WARNS", most), burns)
            if (vccb := nets.get((uid, "VCCB"))) is not None:
                check_voltage(uid, "VCCB", rail(vccb, ground), 5.5, 6.5)
            beyond = ()
            if vccb is not None:  # the other side of a level shifter goes by its own supply
                beyond = [pin for pin, role in part.terminals().items() if role["label"].split(" · ")[-1].startswith("B")]
                other = part.hub.supply_voltage(uid, "VCCB", implicit=False)
            for pin, role in part.terminals().items():
                if pin in beyond:
                    record(uid, "Signal too high", role["label"], driven((uid, pin), ground), (other or 6.0) + .5, 6.5, "V")
                elif pin not in ("VCC", "VCC2", "VCCB", "GND") and not pin.startswith(("NO", "NC", "COM")):  # a relay's contacts stand 250 V
                    name = role["label"] if isinstance(part, LogicIC) else pin
                    if known_rails or alternating:
                        check_voltage(uid, name, rail(nets.get((uid, pin)), ground), *takes)
                    record(uid, "Signal too high", name, driven((uid, pin), ground), *takes, "V")
        elif isinstance(part, BuzzerPart):
            warning, limit = part.RATED_VOLTS
            volts = rail(nets.get((uid, "S")), nets.get((uid, "GND")))
            across = (abs(branch.peak(lambda volts, amps: abs(volts))) for branch in hub.part_branches.get(uid, ()))
            record(uid, "Overvoltage", "S", max(*map(abs, volts), *across), warning, limit, "V")
        elif isinstance(part, SlideSwitchPart):
            record(uid, "Overcurrent", "Contact", abs(engine.measure().edge(uid).mean()) * 1000, part.RATED_AMPS * 1000, part.RATED_AMPS * 2000, "mA")
        elif part.KIND == "multimeter" and part.in_series:
            engine.measure()
            if part.reading is not None:
                record(uid, "Overcurrent", "10A input", abs(part.reading.amps), part.MOST_AMPS, 1.2 * part.MOST_AMPS, "A")
        elif part.KIND == "button" and part.is_down and part.grounded:
            # With one contact wired, the pressed button ties its rail to ground, so it carries whatever the source can deliver.
            amps = max((short_amps(positive, sources) for (positive, _), values in engine.power_rails.items()
                        if positive == nets.get((uid, "P")) for sources in values.values()), default=0.0)
            record(uid, "Overcurrent", "Contact", amps * 1000, part.RATED_AMPS * 1000, part.RATED_AMPS * 1000, "mA")

    for uid, key in engine.board_keys.items():
        if uid in engine.damaged_boards:
            continue
        ground = hub.term_net.get((MCU, board_pin(uid, "GND")))
        if ground is None:
            continue
        for pin, (_, high) in input_limits(key).items():
            limit = {"VIN": 20.0, "5V": 6.0, "3V3": 3.6}[pin]
            check_voltage(uid, input_label(key, pin), rail(hub.term_net.get((MCU, board_pin(uid, pin))), ground),
                          high, limit)
        avr = CHIP_BOARDS.get(key)
        top = hub.logic_volts.get(uid, 5.0) if key in ATTINYS else 5.0 if key == "uno" else 3.3
        warns, breaks = (top + .25, top + .5) if avr else (3.6, 3.6)
        most = (WEAK_PIN_AMPS if key in MICROBITS else PIN_AMPS) * 1000
        gives, takes = 0.0, 0.0
        for pin in avr.PINS if avr else engine.esp_boards[uid].gpio_pins:
            name = pin_name(key, pin)
            terminal = board_pin(uid, pin)
            net, driving = hub.nets[hub.term_net[(MCU, terminal)]], hub.mcu[terminal]["mode"] == "out"
            if net.shorted and driving:
                record(uid, "Overcurrent", name, PIN_SHORT_AMPS * 1000, most, most, "mA")
            elif driving and (amps := hub.net_amps(net) * 1000):
                record(uid, "Overcurrent", name, abs(amps), most, 2 * most, "mA")
                gives, takes = gives + max(0.0, amps), takes + max(0.0, -amps)
            if known_rails or alternating:
                volts = rail(hub.term_net.get((MCU, board_pin(uid, pin))), ground)
                check_voltage(uid, name, volts, warns, breaks)
            record(uid, "Signal too high", name, driven((MCU, terminal), ground), warns, SIGNAL_BREAKS, "V")
        if avr and key not in MICROBITS:
            record(uid, "Overcurrent", "All pins together", max(gives, takes), CHIP_AMPS * 1000, 2 * CHIP_AMPS * 1000, "mA")
    return readings
