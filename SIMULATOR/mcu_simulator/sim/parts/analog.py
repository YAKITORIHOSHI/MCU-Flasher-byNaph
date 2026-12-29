"""Chips that work with voltages: timers, comparators, an op-amp, an optocoupler, voltage regulators, and the PCF8574 port
expander, whose pins are weak outputs. The digital ones are in `integrated.py`.

An output that only pulls down, such as a comparator's, is a conductor to GND that `PinHub.turn` switches.
"""

from __future__ import annotations

from ..pinhub import INPUT_HIGH_VOLTS
from .base import CATALOG, PoweredPart
from .integrated import ICModel, LogicIC

REACH = .001  # volts beyond a threshold at which a chip acts, so that rounding does not send it back and forth

ANALOG_MODELS = (
    ICModel("TIMER_NE555", "555 timer", tuple("GND TRIG OUT RESET CTRL THRES DISCH VCC".split()), "timer",
            ((2, 3, 4, 5, 6, 7),), supply_range=(4.5, 18.0), most_amps=.2),
    ICModel("TIMER_NE556", "556 dual timer", tuple("1DISCH 1THRES 1CTRL 1RESET 1OUT 1TRIG GND 2TRIG 2OUT 2RESET 2CTRL "
                                                   "2THRES 2DISCH VCC".split()), "timer",
            ((6, 5, 4, 3, 2, 1), (8, 9, 10, 11, 12, 13)), supply_range=(4.5, 18.0), most_amps=.2),
    ICModel("OPAMP_LM741", "741 op-amp", tuple("NULL1 IN− IN+ V− NULL2 OUT V+ NC".split()), "amplifier",
            supply="V+", supply_range=(4.5, 36.0), ground="V−"),
    ICModel("COMPARATOR_LM393", "LM393 comparator", tuple("1OUT 1IN− 1IN+ GND 2IN+ 2IN− 2OUT VCC".split()), "comparator",
            ((1, 3, 2), (7, 5, 6)), supply_range=(2.0, 36.0), most_amps=.02),
    ICModel("COMPARATOR_LM339", "LM339 comparator",
            tuple("2OUT 1OUT VCC 1IN− 1IN+ 2IN− 2IN+ 3IN− 3IN+ 4IN− 4IN+ GND 4OUT 3OUT".split()), "comparator",
            ((2, 5, 4), (1, 7, 6), (14, 9, 8), (13, 11, 10)), supply_range=(2.0, 36.0), most_amps=.02),
    ICModel("OPTOCOUPLER_4N35", "4N35 optocoupler", tuple("A K NC E C B".split()), "optocoupler", supply=None),
    ICModel("EXPANDER_PCF8574", "PCF8574 port expander",
            tuple("A0 A1 A2 P0 P1 P2 P3 GND P4 P5 P6 P7 /INT SCL SDA VCC".split()), "expander", supply_range=(2.5, 6.0)),
)


class AnalogIC(LogicIC):
    """Works its state out in ``_evaluate`` and hands it over in one go, as an answer can bring it back there at once."""
    WATCHES = True

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.switches = {index: 0 for index in self.transistors()}

    def transistors(self):
        """The numbers of the conductors that are switched."""
        return range(len(self.MODEL.channels))

    def listens(self, pin):
        return pin.isdecimal()

    def on_net(self, name, net, cycles):
        if name not in self._outputs:
            self._evaluate()

    def _supply(self) -> float:
        """What the chip runs from, or 0 while that is not enough."""
        volts = 0.0 if self.broken else self.hub.supply_voltage(self.id, implicit=False)
        low, high = self.MODEL.supply_range
        return min(volts, high) if volts >= low else 0.0

    def _volts(self, pin) -> float:
        return self.hub.volts((self.id, self.terminal_name(pin)))

    def _wired(self, pin) -> bool:
        return (self.id, self.terminal_name(pin)) in self.hub.wired


class TimerIC(AnalogIC):
    """The 555: a flip-flop that TRIG sets below a third of the supply and THRES clears above two thirds."""
    SUPPLY_WARNS = 16.0

    def transistors(self):
        return range(2, 3 * len(self.MODEL.channels), 3)

    def conductors(self):
        """The three resistors of 5 kΩ, which set both thresholds at CTRL, and the transistor at DISCH."""
        return tuple(path for _, _, _, control, _, discharge in self.MODEL.channels for path in (
            ("VCC", str(control), 5000.0, 0.0), (str(control), "GND", 10_000.0, 0.0), (str(discharge), "GND", 15.0, 0.0)))

    def _evaluate(self, changed=None):
        vcc, outputs, switches = self._supply(), {}, {}
        if not vcc:
            self._forget()
        for number, (trigger, out, reset, control, threshold, _) in enumerate(self.MODEL.channels if vcc else ()):
            upper, state = self._volts(control), self._bits.get(out, 0)
            if self._wired(reset) and self._volts(reset) < .7:
                state = 0
            elif self._volts(trigger) < upper / 2:
                state = 1
            elif self._volts(threshold) > upper:
                state = 0
            self._bits[out] = state
            outputs[str(out)] = state, vcc - 1.5
            switches[3 * number + 2] = 1 - state
        self._give(outputs, switches=switches or dict.fromkeys(self.transistors(), 0))
        self.hub.watch(self.id)

    def thresholds(self):
        found = {}
        for trigger, out, _, control, threshold, _ in self.MODEL.channels if self._outputs else ():
            upper = self._volts(control)
            if self._bits.get(out):
                found[str(threshold)] = upper + REACH
            else:
                found[str(trigger)] = upper / 2 - REACH
        return found


class ComparatorIC(AnalogIC):
    """Its outputs pull down while IN− is above IN+ and let go otherwise, so they need a pull-up resistor."""

    def conductors(self):
        return tuple((str(out), "GND", 35.0, 0.0) for out, _, _ in self.MODEL.channels)

    def _sinks(self, number, plus, minus):
        nets = self._net(plus), self._net(minus)
        pulse = next((net.pwm for net in nets if net.pwm is not None and net.source is not None), None)
        plus, minus = self._volts(plus), self._volts(minus)
        if pulse is None:
            return int(minus - plus > (-REACH if self.switches[number] else REACH))
        # shortcut: two PWM inputs switch in step here, as those of one timer do.
        high, low = (minus > plus for plus, minus in (
            [net.high * on if net.pwm is not None and net.source is not None else volts for net, volts in zip(nets, (plus, minus))]
            for on in (1, 0)))
        return int(high) if high == low else (pulse[0] if high else 1 - pulse[0], pulse[1])

    def _evaluate(self, changed=None):
        on = self._supply() > 0
        self._give({}, switches={number: self._sinks(number, plus, minus) if on else 0
                                 for number, (_, plus, minus) in enumerate(self.MODEL.channels)})
        self.hub.watch(self.id)

    def thresholds(self):
        if not self._supply():
            return {}
        found = {}
        for number, (_, plus, minus) in enumerate(self.MODEL.channels):
            beyond = 1.5 * REACH if self.switches[number] == 1 else -1.5 * REACH
            found |= {str(plus): self._volts(minus) + beyond, str(minus): self._volts(plus) - beyond}
        return found


class AmplifierIC(AnalogIC):
    """An op-amp: it moves its output until both inputs are equal, or as far as the supply lets it."""
    OUT, PLUS, MINUS = "6", "3", "2"
    MARGIN = 1.0  # volts to each supply that a 741's output does not reach

    def terminals(self):
        found = super().terminals()
        found[self.OUT]["kind"] = "analog"
        return found

    def _gap(self, volts) -> float:
        """How far IN+ would be above IN− with this output voltage."""
        plus, minus = self.hub.trial(self.id, self.OUT, volts, (self.PLUS, self.MINUS))
        return plus - minus

    def _wanted(self, vcc) -> float:
        low, high = self.MARGIN, vcc - self.MARGIN
        below, above = self._gap(low), self._gap(high)
        if below <= 0 <= above:  # feedback to IN+ holds the output where it is, as in a Schmitt trigger
            return high if (self._analog_volts or 0.0) > vcc / 2 else low
        if above >= 0 or below <= 0:
            return high if above >= 0 else low
        for _ in range(12):  # exact at once, unless a diode in the feedback bends the way there
            volts = low + (high - low) * below / (below - above)
            gap = self._gap(volts)
            if abs(gap) < 1e-6:
                break
            if gap > 0:
                low, below = volts, gap
            else:
                high, above = volts, gap
        return volts

    def on_net(self, name, net, cycles):
        if name != self.OUT:
            self._evaluate()

    def _evaluate(self, changed=None):
        vcc = self._supply()
        volts = round(self._wanted(vcc), 6) if vcc and self._wired(int(self.OUT)) else None
        before = self._analog_volts
        if (volts is None) != (before is None) or volts is not None and abs(volts - before) > 2e-5:
            self._analog_volts = volts
            self.hub.outputs_changed(self.id, (self.OUT,))
        self.hub.watch(self.id)

    def thresholds(self):
        vcc, out = self._supply(), self._analog_volts
        if not vcc or out is None or self.MARGIN < out < vcc - self.MARGIN:
            return {}
        beyond = REACH if out > vcc / 2 else -REACH
        return {self.PLUS: self._volts(2) - beyond, self.MINUS: self._volts(3) + beyond}


class OptocouplerIC(AnalogIC):
    """An LED that switches a transistor by light, so nothing but light joins its two sides."""
    WATCHES = False
    LIGHT_AMPS = 1e-4

    def __init__(self, pid, props=None):
        self._ohms = 20.0
        super().__init__(pid, props)

    def transistors(self):
        return 1,

    def conductors(self):
        return ("1", "2", 10.0, 1.15), ("5", "4", self._ohms, .1)

    def on_current(self, pins, flow, strength, nominal, cycles):
        if pins != ("1", "2"):
            return
        shining = [(share, amps) for share, _, amps in flow if amps > self.LIGHT_AMPS]
        share = sum(share for share, _ in shining)
        if shining:
            # shortcut: a weak light makes the transistor a larger resistor. A real one limits the current to about what
            # the LED takes, use that once someone drives more than 20 mA with it.
            ohms = round(max(20.0, .2 * share / sum(share * amps for share, amps in shining)), 1)
            if abs(ohms - self._ohms) > .02 * self._ohms:
                self._ohms = ohms
                for branch in self.hub.part_branches[self.id]:
                    if branch.index == 1:
                        branch.siemens = 1 / ohms
                self.hub.forget_solved()
                self.switches[1] = None  # not what it was, so that it is worked out again
        self.hub.turn(self.id, {1: 0 if not shining else 1 if share > .999 else (share, self.hub.pwm_rate((self.id, "1"), (self.id, "2")))})

    def on_net(self, name, net, cycles):
        pass

    def on_rewire(self):
        self.hub.turn(self.id, {1: 0})  # dark until a current says otherwise

    def _evaluate(self, changed=None):
        pass


class ExpanderIC(AnalogIC):
    """The PCF8574: eight pins over I2C. A 1 only pulls a pin up weakly, so it is also how a pin becomes an input."""
    WATCHES = False
    FAST_SIGNALS = True
    ESP_BUS = "I2C"
    PORT = 4, 5, 6, 7, 9, 10, 11, 12
    INT = "13"

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None
        self._latch, self._seen = 255, None

    def transistors(self):
        return range(8)

    def conductors(self):
        return tuple(("VCC", str(pin), 25_000.0, 0.0) for pin in self.PORT)

    def on_attached(self, engine):
        self._engine = engine

    @property
    def powered(self) -> bool:
        return self._supply() > 0

    @property
    def i2c_address(self) -> int:
        """0x20 to 0x27. An open address pin counts as LOW, though a real one needs a wire."""
        return 0x20 + sum((self._volts(pin) > INPUT_HIGH_VOLTS) << bit for bit, pin in enumerate((1, 2, 3)) if self._wired(pin))

    def _forget(self):
        super()._forget()
        self._latch, self._seen = 255, None

    def _pins(self) -> int:
        return sum(self._level(pin) << bit for bit, pin in enumerate(self.PORT))

    def _evaluate(self, changed=None):
        vcc = self._supply()
        if not vcc:
            self._forget()
            self._give({}, switches=dict.fromkeys(range(8), 0))
            return
        bits = [self._latch >> bit & 1 for bit in range(8)]
        outputs = {str(pin): (0, vcc) for pin, on in zip(self.PORT, bits) if not on}
        if self._seen is not None and self._seen != self._pins():
            outputs[self.INT] = 0, vcc
        self._give(outputs, switches=dict(enumerate(bits)))
        if self._seen is None:
            self._seen = self._pins()

    def on_net(self, name, net, cycles):
        if name in ("1", "2", "3") and self._engine is not None:
            self._engine._wiring_dirty = True  # it answers at another address
        elif name not in ("SDA", "SCL", self.INT):
            self._evaluate()

    def _noticed(self):
        """A transfer clears the interrupt."""
        self._seen = self._pins()
        self._evaluate()

    def i2c_start(self, read=False):
        pass

    def i2c_write(self, byte):
        if not self.powered:
            return False
        self._latch = byte
        self._evaluate()
        self._noticed()
        return True

    def i2c_read(self, ack=True):
        self._noticed()
        return self._seen, True

    def i2c_stop(self):
        pass


_CLASSES = {"timer": TimerIC, "amplifier": AmplifierIC, "comparator": ComparatorIC, "optocoupler": OptocouplerIC,
            "expander": ExpanderIC}
for model in ANALOG_MODELS:
    CATALOG[model.kind] = type(model.asset, (_CLASSES[model.operation],), {
        "KIND": model.kind, "LABEL": model.label, "SIZE": (len(model.pins) // 2 * 15 + 12, 55), "MODEL": model})


class Warms:
    """A regulator turns what it takes away into heat, and rests while it is too hot."""
    CALM = True
    IDLE_AMPS = .005
    HOT, COOL = 150.0, 130.0  # °C at which it switches itself off and on again
    WARM_SECONDS = 3.0  # shortcut: a real one takes about a minute, which nobody waits for here
    celsius, resting = 25.0, False

    def tick(self, dt, cycles):
        warmest = 25.0 + self.watts * self.KELVIN_PER_WATT
        if abs(warmest - self.celsius) < .5 and not self.resting:
            return
        self.celsius += (warmest - self.celsius) * min(1.0, dt / self.WARM_SECONDS)
        # Beyond its limit a real one gives less voltage. Here it gets hot and rests, which protects it just the same.
        resting = self.celsius > (self.COOL if self.resting else self.HOT)
        if resting != self.resting:
            self.resting = resting
            self._regulate()

    def on_clock_reset(self):
        self.celsius, self.resting = 25.0, False
        if self.hub:
            self._regulate()


class Regulator(Warms, PoweredPart):
    """Makes a steady voltage out of a higher one. It hands on the current that it takes in and turns the rest into heat."""
    SIZE = (60, 110)  # a TO-220 case at its real size beside the breadboards
    SUPPLY_MIN = 3.0
    PINS = ()  # its legs from left to right: (terminal, label)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.output_voltage, self.mode = None, ""
        self._conductance = 0.0

    def terminals(self):
        roles = {"VCC": {"kind": "power"}, "GND": {"kind": "power"}, "V+": {"kind": "power", "rail": True}}
        return {pin: {**roles[pin], "label": f"{number} · {label}"} for number, (pin, label) in enumerate(self.PINS, 1)}

    # What `sim/power.py` asks every supply for.
    @property
    def is_on(self) -> bool:
        return self.output_voltage is not None

    @property
    def setpoint(self):
        return self.output_voltage

    @property
    def most_amps(self) -> float:
        return self.MOST_AMPS

    def set_load_conductance(self, siemens):
        self._conductance = siemens

    @property
    def supply_voltage(self) -> float:
        volts = self.hub.supply_voltage(self.id, implicit=False) if self.hub and not self.broken else 0.0
        return volts if volts >= self.SUPPLY_MIN else 0.0

    def pin_drive(self, pin):
        return (1, self.output_voltage) if pin == "V+" and self.is_on else (None, None)

    @property
    def amps(self) -> float:
        """What it delivers to resistors, LEDs, boards and modules."""
        if not self.is_on:
            return 0.0
        net = self.hub.nets[self.hub.term_net[self.id, "V+"]]
        return self.MOST_AMPS if net.shorted else self.hub.amps_out(net) + self._conductance * self.output_voltage

    @property
    def watts(self) -> float:
        """The heat."""
        volts = self.supply_voltage
        return max(0.0, (volts - (self.output_voltage or 0.0)) * self.amps + volts * self.IDLE_AMPS)

    def load_amps(self, volts):
        return self.amps + self.IDLE_AMPS if volts >= self.SUPPLY_MIN else 0.0

    def on_net(self, name, net, cycles):
        if name != "V+":
            self._regulate()

    def on_rewire(self):
        self._regulate()

    def _regulate(self):
        volts = 0.0 if self.resting else self.supply_voltage
        output = round(min(self.VOLTS, volts - self.DROPOUT), 2) if volts else None
        if output != self.output_voltage:
            self.output_voltage = output
            self.hub.turned = True  # the boards behind it may start or stop
            self.hub.outputs_changed(self.id, ("V+",))

    def state(self):
        return {"volts": self.output_voltage or 0.0, "amps": self.amps if self.hub else 0.0, "celsius": self.celsius,
                "resting": self.resting}


class Lm7805Part(Regulator):
    KIND, LABEL = "lm7805", "L7805 regulator 5 V"
    ART = "REGULATOR_LM7805"
    PINS = ("VCC", "IN"), ("GND", "GND"), ("V+", "OUT")
    VOLTS, DROPOUT, MOST_AMPS, KELVIN_PER_WATT, SUPPLY_MAX = 5.0, 2.0, 1.5, 62.0, 35.0


class L7806Part(Lm7805Part):
    KIND, LABEL, ART, VOLTS = "l7806", "L7806 regulator 6 V", "REGULATOR_L7806", 6.0


class L7809Part(Lm7805Part):
    KIND, LABEL, ART, VOLTS = "l7809", "L7809 regulator 9 V", "REGULATOR_L7809", 9.0


class L7812Part(Lm7805Part):
    KIND, LABEL, ART, VOLTS = "l7812", "L7812 regulator 12 V", "REGULATOR_L7812", 12.0


class L7815Part(Lm7805Part):
    KIND, LABEL, ART, VOLTS = "l7815", "L7815 regulator 15 V", "REGULATOR_L7815", 15.0


class L7824Part(Lm7805Part):
    KIND, LABEL, ART, VOLTS = "l7824", "L7824 regulator 24 V", "REGULATOR_L7824", 24.0
    SUPPLY_MAX = 40.0


class Ld1117Part(Regulator):
    KIND, LABEL = "ld1117v33", "LD1117V33 regulator"
    ART = "REGULATOR_LD1117V33"
    PINS = ("GND", "GND"), ("V+", "OUT"), ("VCC", "IN")
    VOLTS, DROPOUT, MOST_AMPS, KELVIN_PER_WATT, SUPPLY_MAX = 3.3, 1.1, .8, 50.0, 15.0


REGULATORS = Lm7805Part, L7806Part, L7809Part, L7812Part, L7815Part, L7824Part, Ld1117Part
CATALOG.update({part.KIND: part for part in REGULATORS})
