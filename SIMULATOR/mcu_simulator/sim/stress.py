"""Electrical stress estimates for the simulator's idealized loads and rails."""

from dataclasses import dataclass
from math import isclose

from .avr.machine import BOARD_PINS
from .dc_load import LED_DROP, diode_resistance, diodes
from .parts.base import PoweredPart
from .parts.integrated import DCSupply, LogicIC
from .pinhub import MCU, board_pin
from .power import input_label, input_limits, usb_amps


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
        title = "Damaged" if broken else self.title
        if not broken and self.reading > self.limit + 1e-6:
            title = f"Burning · {title}"
        message = (f"{self.terminal} measured {self.reading:.3g} {self.unit}. "
                   f"Warning above {self.warning:g} {self.unit}. Damage above {self.limit:g} {self.unit}.")
        if broken:
            message = f"{self.title}. {message} Correct the circuit and press Reset."
        return title, message, broken


def _drive(engine, net):
    if net.shorted:
        return None
    signals = set()
    hub = engine.hub
    for kind, key in net.members:
        if kind == MCU:
            pin = hub.mcu.get(key)
            if pin is None or pin["mode"] != "out" or (net.pwm is not None and pin["duty"] is None):
                continue
            uid = key[0] if isinstance(key, tuple) else MCU
            high = 5.0 if engine.board_keys[uid] == "uno" else 3.3
            ground = hub.term_net[(MCU, board_pin(uid, "GND"))]
            if pin["duty"] is None:
                signals.add(((pin.get("rail_voltage") or high) * pin["level"], 1.0, ground))
            else:
                signals.add((high, pin["duty"], ground))
        elif (part := engine.parts.get(kind)) is not None and not part.broken and net.pwm is None:
            ground = hub.term_net.get((kind, "GND"))
            if ground is None:
                continue
            level, volts = part.pin_drive(key)
            if hub._part_terminals[kind].get(key, {}).get("kind") == "analog":
                volts = net.analog
            if level == 0 or volts is not None:
                signals.add((0.0 if level == 0 else volts, 1.0, ground))
    return signals.pop() if len(signals) == 1 else None


def _lead(engine, terminal):
    # shortcut: follow one resistive path to a driver, use the DC solution for parallel loads.
    lead = None
    for net, resistors in engine.hub.resistor_path(terminal):
        if (signal := _drive(engine, net)) is None:
            continue
        if not resistors:
            return signal, ()
        if lead is not None and lead[0] != signal:
            return None
        if lead is None or sum(r.resistance for r in resistors) < sum(r.resistance for r in lead[1]):
            lead = signal, resistors
    return lead


def _drops(first, second):
    a, duty_a, ground_a = first
    b, duty_b, ground_b = second
    if ground_a != ground_b:
        return ()
    # shortcut: PWM heat uses averaged power and independent duty cycles, use waveforms for synchronized outputs.
    return ((a - b, duty_a * duty_b), (a, duty_a * (1 - duty_b)), (-b, (1 - duty_a) * duty_b))


def stress_readings(engine):
    hub = engine.hub
    known_rails = {pair: next(iter(values)) for pair, values in engine.power_rails.items()
                   if len(values) == 1 and pair[0] != pair[1]}
    solutions = []
    for supply in engine.parts.values():
        if isinstance(supply, DCSupply) and (voltage := supply.node_voltages()):
            # A single-supply solution cannot describe a branch driven by another source.
            ground = hub.term_net[(supply.id, "GND")]
            if all(not hub.nets[node].shorted and ((drive := _drive(engine, hub.nets[node])) is None
                   or (drive[1:] == (1.0, ground) and isclose(drive[0], value, abs_tol=.001)))
                   for node, value in voltage.items()):
                solutions.append(voltage)

    readings = {}

    def record(uid, title, terminal, value, warning, limit, unit):
        if value <= warning + 1e-6:
            return
        sample = Stress(title, terminal, value, warning, limit, unit)
        previous = readings.get(uid)
        if previous is None or sample.severity > previous.severity:
            readings[uid] = sample

    def rail(positive, ground):
        return known_rails.get((positive, ground), -known_rails.get((ground, positive), 0.0))

    def check_voltage(uid, terminal, volts, warning, limit):
        if volts < 0:
            record(uid, "Reverse polarity", terminal, -volts, .1, .5, "V reverse")
        else:
            record(uid, "Overvoltage", terminal, volts, warning, limit, "V")

    def dissipation(resistor, watts):
        limit = resistor.RATED_WATTS
        record(resistor.id, "Overheating", "Resistor", watts, .8 * limit, limit, "W")

    def short_amps(positive, sources):
        supplies = (engine.parts.get(uid) for uid in sources)
        usb = max((usb_amps(key) for uid, key in engine.board_keys.items() if positive in (
            hub.term_net.get((MCU, board_pin(uid, "5V"))), hub.term_net.get((MCU, board_pin(uid, "3V3"))))), default=0.0)
        return max((supply.props["current_limit"] if supply is not None else usb for supply in supplies), default=0.0)

    def solved_drop(a, b):
        for voltage in solutions:
            if a in voltage and b in voltage:
                return ((voltage[a] - voltage[b], 1.0),)
        return None

    for part in engine.parts.values():
        if part.broken:
            continue
        uid = part.id
        nets = hub.term_net
        if part.KIND == "resistor":
            a, b = (nets[(uid, pin)] for pin in ("1", "2"))
            drops = solved_drop(a, b)
            if drops is None and (first := _drive(engine, hub.nets[a])) is not None:
                if (second := _drive(engine, hub.nets[b])) is not None:
                    drops = _drops(first, second) if a != b else ()
            if drops:
                dissipation(part, sum(volts * volts * duty for volts, duty in drops) / part.resistance)
        elif (pins := diodes(part)):
            for anode, cathode in pins:
                a, b = nets[(uid, anode)], nets[(uid, cathode)]
                if a == b:
                    continue
                drops = solved_drop(a, b)
                ohms, series = diode_resistance(part), ()
                if drops is None:
                    first, second = _lead(engine, (uid, anode)), _lead(engine, (uid, cathode))
                    if first is None or second is None:
                        continue
                    drops = _drops(first[0], second[0])
                    series = first[1] + second[1]
                    ohms += sum(resistor.resistance for resistor in series)
                currents = [(max(0.0, volts - LED_DROP) / ohms, duty) for volts, duty in drops]
                name = part.LABEL if part.KIND == "led" else f"{anode if anode != 'COM' else cathode} channel"
                record(uid, "Overcurrent", name, sum(amps * duty for amps, duty in currents) * 1000, 20, 30, "mA")
                peak = max((amps for amps, duty in currents if duty > 0), default=0.0)
                record(uid, "Peak overcurrent", name, peak * 1000, 120, 160, "mA")
                reverse = max((-volts for volts, duty in drops if duty > 0), default=0.0)
                record(uid, "Reverse voltage", name, reverse, 4, 5, "V")
                for resistor in series:
                    dissipation(resistor, sum(amps * amps * duty for amps, duty in currents) * resistor.resistance)
        elif isinstance(part, (PoweredPart, LogicIC)):
            ground = nets.get((uid, "GND"))
            max_vcc = part.SUPPLY_MAX if isinstance(part, PoweredPart) else part.MODEL.supply_range[1]
            label = part.MODEL.supply if isinstance(part, LogicIC) else "VCC"
            check_voltage(uid, label, rail(nets.get((uid, "VCC")), ground), max_vcc, max_vcc)
            if (vccb := nets.get((uid, "VCCB"))) is not None:
                check_voltage(uid, "VCCB", rail(vccb, ground), 5.5, 5.5)
            if known_rails:
                tolerance = max(max_vcc, getattr(part, "INPUT_MAX", 0.0))
                for pin, role in part.terminals().items():
                    if pin not in ("VCC", "VCCB", "GND"):
                        name = role["label"] if isinstance(part, LogicIC) else pin
                        check_voltage(uid, name, rail(nets.get((uid, pin)), ground), tolerance, tolerance)
        elif part.KIND == "buzzer":
            warning, limit = part.RATED_VOLTS[part.props["kind"]]
            volts = rail(nets.get((uid, "S")), nets.get((uid, "GND")))
            record(uid, "Overvoltage", "S", abs(volts), warning, limit, "V")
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
        if known_rails:
            pins = BOARD_PINS if key == "uno" else engine.esp_boards[uid].gpio_pins
            for pin in pins:
                name = f"D{pin}" if key == "uno" else f"GPIO{pin}"
                volts = rail(hub.term_net.get((MCU, board_pin(uid, pin))), ground)
                check_voltage(uid, name, volts, 5.25 if key == "uno" else 3.6, 5.5 if key == "uno" else 3.6)
    return readings
