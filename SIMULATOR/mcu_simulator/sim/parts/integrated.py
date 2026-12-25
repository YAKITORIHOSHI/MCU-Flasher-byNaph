"""Pinouts and ideal digital behavior for the bundled IC packages."""

from dataclasses import dataclass
from itertools import product
from math import copysign, inf, prod, sin, sqrt, tau

from ..dc_load import DCLoad
from ..pinhub import AC_PHASES
from ..transient import CLOCK_HZ
from .base import CATALOG, Part, PropDef


class DCSupply(Part):
    KIND = "dc-supply"
    LABEL = "DC power supply"
    SIZE = (177, 180)
    voltage = PropDef("float", 5.0, "Voltage setpoint (V)", minimum=0, maximum=60, step=.1)
    current_limit = PropDef("float", 20.0, "Current limit (A)", minimum=0, maximum=20, step=.001)
    power_limit = PropDef("float", 300.0, "Power limit (W)", minimum=0, maximum=300, step=.01)
    enabled = PropDef("bool", True, "Output enabled")

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._load = DCLoad(pid, (), {})
        self._load_conductance = 0.0
        self.output_voltage = None
        self.on_prop(None, None)

    def terminals(self):
        return {"V+": {"label": "Positive output", "rail": True},
                "GND": {"label": "Negative output (ground)", "ground": True}}

    def spec(self):
        return f"{self.props['voltage']:g} V"

    def pin_drive(self, pin):
        if pin == "GND":
            return 0, None
        if self.output_voltage is not None:
            return int(self.output_voltage > 0), self.output_voltage
        return None, None

    def refresh_load(self, parts):
        self._load = DCLoad(self.id, parts, self.hub.term_net, behind=self.hub.loads_behind())
        self.on_prop(None, None)

    def set_load_conductance(self, conductance):
        if conductance != self._load_conductance:
            self._load_conductance = conductance
            self.on_prop(None, None)

    def on_prop(self, name, value):
        previous = self.output_voltage
        if self.props["enabled"] and self.live:
            self.output_voltage, self.amps, self.mode = self._load.limit(
                self.props["voltage"], self.props["current_limit"], self.props["power_limit"], self._load_conductance)
        else:
            self.output_voltage, self.amps, self.mode = None, 0.0, ""
        if self.hub and name == "enabled":
            # What feeds the net now comes first, so a board with USB takes over before a display there sees a gap.
            self.hub.load_changed()
        if self.hub and self.output_voltage != previous:
            self.hub.outputs_changed(self.id, ("V+",))

    def state(self):
        volts = self.output_voltage or 0.0
        return {"volts": volts, "amps": self.amps, "watts": None if self.amps is None else volts * self.amps,
                "mode": self.mode, "enabled": self.props["enabled"],
                "settings": (self.props["voltage"], self.props["current_limit"], self.props["power_limit"])}


MOST_STEPS = 8  # of a wave, in one tick


class ACSupply(Part):
    """A bench supply for alternating current. Its output swings through zero, so half of the time it is negative."""
    KIND = "ac-supply"
    LABEL = "AC power supply"
    SIZE = DCSupply.SIZE
    voltage = PropDef("float", 12.0, "Voltage (V RMS)", minimum=0, maximum=250, step=.1)
    frequency = PropDef("float", 60.0, "Frequency (Hz)", minimum=1, maximum=400, step=1)
    current_limit = PropDef("float", 2.0, "Current limit (A RMS)", minimum=0, maximum=10, step=.01)
    enabled = PropDef("bool", True, "Output enabled")
    SINE = tuple(sqrt(2) * sin(tau * (step + .5) / AC_PHASES) for step in range(AC_PHASES))

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._loads = DCLoad(pid, (), {}), DCLoad(pid, (), {})
        self._angle = 0.0  # cycles since the output was switched on
        self._swept = 0
        self.phase = 0
        self.waves = ()  # (volts, amps) in each step of a cycle
        self.on_prop(None, None)

    def terminals(self):
        return {"V~": {"label": "L (alternating output)", "rail": True, "ac": True},
                "GND": {"label": "N (return)", "ground": True}}

    def spec(self):
        return f"{self.props['voltage']:g} V, {self.props['frequency']:g} Hz"

    def pin_drive(self, pin):
        if pin == "GND":
            return 0, None
        if self.waves:
            volts = self.waves[self.phase][0]
            return int(volts > 0), volts
        return None, None

    def refresh_load(self, parts):
        line, neutral = (self.hub.term_net.get((self.id, pin)) for pin in ("V~", "GND"))
        parts = tuple(parts)
        self._loads = tuple(DCLoad(self.id, parts, self.hub.term_net, rail=rail, behind=self.hub.loads_behind())
                            for rail in ((line, neutral), (neutral, line)))
        self.on_prop(None, None)

    def on_prop(self, name, value):
        previous = self.waves
        self.waves = ()
        self.mode = ""
        if self.props["enabled"] and self.live:
            peak_amps = self.props["current_limit"] * sqrt(2)
            waves = []
            self.mode = "AC"
            for unit in self.SINE:
                volts, amps, mode = self._loads[unit < 0].limit(abs(unit) * self.props["voltage"], peak_amps, inf)
                if mode == "CC":
                    self.mode = mode
                waves.append((round(copysign(volts, unit), 6), amps))
            self.waves = tuple(waves)
        if self.hub and name == "enabled":
            self.hub.load_changed()
        if self.hub and self.waves != previous:
            self.hub.outputs_changed(self.id, ("V~",))

    @property
    def peak(self) -> float:
        return max((abs(volts) for volts, _ in self.waves), default=0.0)

    def on_clock_reset(self):
        self._angle, self.phase = 0.0, 0

    def tick(self, dt, cycles):
        if not self.waves:
            return
        angle = self._angle + dt * self.props["frequency"]
        first, last = int(self._angle * AC_PHASES) + 1, int(angle * AC_PHASES)
        steps = range(max(first, last + 1 - 10 * AC_PHASES), last + 1)
        behind = CLOCK_HZ / (AC_PHASES * self.props["frequency"])
        if len(steps) > MOST_STEPS and not self.hub.charges:
            # Only a capacitor needs a fast wave in order. For the rest a few steps at a time keep all of them known.
            steps = *range(self._swept, self._swept + MOST_STEPS - 1), last
            self._swept = (self._swept + MOST_STEPS - 1) % AC_PHASES
            behind = 0
        try:
            for step in steps:
                self.hub.moment = round(cycles - (angle * AC_PHASES - step) * behind)
                self.phase = step % AC_PHASES
                self.hub.outputs_changed(self.id, ("V~",))
        finally:
            self.hub.moment = None
        self._angle = angle % 1.0

    def state(self):
        volts, amps = (sqrt(sum(wave[index] ** 2 for wave in self.waves) / AC_PHASES) for index in (0, 1))
        return {"volts": round(volts, 4), "amps": round(amps, 6), "watts": sum(abs(v) * a for v, a in self.waves) / AC_PHASES,
                "hertz": self.props["frequency"], "mode": self.mode, "enabled": self.props["enabled"],
                "settings": (self.props["voltage"], self.props["frequency"], self.props["current_limit"])}


SUPPLIES = (DCSupply, ACSupply)


@dataclass(frozen=True)
class ICModel:
    asset: str
    label: str
    pins: tuple[str, ...]
    operation: str
    channels: tuple = ()
    supply: str = "VCC"
    supply_range: tuple[float, float] = (2.0, 6.0)

    @property
    def kind(self):
        return "ic-" + self.asset.rsplit("_", 1)[-1].lower()


def _gate(asset, label, operation, channels, *, count=14, vcc=None, ground=None):
    pins = ["NC"] * count
    pins[(vcc or count) - 1] = "VCC"
    pins[(ground or count // 2) - 1] = "GND"
    for index, (output, inputs) in enumerate(channels, 1):
        pins[output - 1] = f"{index}Y"
        for offset, pin in enumerate(inputs):
            pins[pin - 1] = f"{index}{chr(ord('A') + offset)}"
    return ICModel(asset, label, tuple(pins), operation, channels)


_QUAD = ((3, (1, 2)), (6, (4, 5)), (8, (9, 10)), (11, (12, 13)))
_TRIPLE = ((12, (1, 2, 13)), (6, (3, 4, 5)), (8, (9, 10, 11)))
_DUAL = ((6, (1, 2, 4, 5)), (8, (9, 10, 12, 13)))
_HEX = ((2, (1,)), (4, (3,)), (6, (5,)), (8, (9,)), (10, (11,)), (12, (13,)))
_BUFFER = tuple(zip((3, 6, 8, 11), ((2,), (5,), (9,), (12,))))
_TRANSCEIVER = "DIR A1 A2 A3 A4 A5 A6 A7 A8 GND B8 B7 B6 B5 B4 B3 B2 B1 /OE VCC".split()

MODELS = (
    _gate("AND_74HC08", "74HC08 AND", "and", _QUAD),
    _gate("AND3_74HC11", "74HC11 AND", "and", _TRIPLE),
    _gate("AND4_74HC21", "74HC21 AND", "and", _DUAL),
    _gate("NAND_74HC00", "74HC00 NAND", "nand", _QUAD),
    _gate("NAND3_74HC10", "74HC10 NAND", "nand", _TRIPLE),
    _gate("NAND4_74HC20", "74HC20 NAND", "nand", _DUAL),
    _gate("NAND8_74HC30", "74HC30 NAND", "nand", ((8, (1, 2, 3, 4, 5, 6, 11, 12)),)),
    _gate("NAND_SCHMITT_74HC132", "74HC132 NAND", "nand", _QUAD),
    _gate("NOR_74HC02", "74HC02 NOR", "nor", ((1, (2, 3)), (4, (5, 6)), (10, (8, 9)), (13, (11, 12)))),
    _gate("NOR3_74HC27", "74HC27 NOR", "nor", _TRIPLE),
    _gate("NOR4_74HC4002", "74HC4002 NOR", "nor", ((1, (2, 3, 4, 5)), (13, (9, 10, 11, 12)))),
    _gate("NOT_74HC04", "74HC04 NOT", "nor", _HEX),
    _gate("NOT_SCHMITT_74HC14", "74HC14 NOT", "nor", _HEX),
    _gate("OR_74HC32", "74HC32 OR", "or", _QUAD),
    _gate("OR3_74HC4075", "74HC4075 OR", "or", ((6, (3, 4, 5)), (9, (1, 2, 8)), (10, (11, 12, 13)))),
    _gate("XOR_74HC86", "74HC86 XOR", "xor", _QUAD),
    _gate("XNOR_74HC7266", "74HC7266 XNOR", "xnor", ((3, (1, 2)), (4, (5, 6)), (10, (8, 9)), (11, (12, 13)))),
    _gate("LEVEL_IN_74HC4050", "74HC4050 buffer", "or", ((2, (3,)), (4, (5,)), (6, (7,)),
          (10, (9,)), (12, (11,)), (15, (14,))), count=16, vcc=1),
    ICModel("BUFFER_74HC125", "74HC125 buffer", tuple("/1OE 1A 1Y /2OE 2A 2Y GND 3Y 3A /3OE 4Y 4A /4OE VCC".split()),
            "buffer", _BUFFER),
    ICModel("LEVEL_OUT_74AHCT125", "74AHCT125 buffer", tuple("/1OE 1A 1Y /2OE 2A 2Y GND 3Y 3A /3OE 4Y 4A /4OE VCC".split()),
            "buffer", _BUFFER, supply_range=(4.5, 5.5)),
    ICModel("LEVEL_IN_74LVC245", "74LVC245 transceiver", tuple(_TRANSCEIVER), "transceiver", supply_range=(1.65, 3.6)),
    ICModel("LEVEL_OUT_74HCT245", "74HCT245 transceiver", tuple(_TRANSCEIVER), "transceiver", supply_range=(4.5, 5.5)),
    ICModel("REGISTER_IN_74HC165", "74HC165 register", tuple("/PL CP D4 D5 D6 D7 /Q7 GND Q7 DS D0 D1 D2 D3 /CE VCC".split()), "shift-in"),
    ICModel("REGISTER_OUT_74HC595", "74HC595 register", tuple("QB QC QD QE QF QG QH GND QH′ /SRCLR SRCLK RCLK /OE SER QA VCC".split()), "shift-out"),
    ICModel("LEVEL_BIDIR_TXS0108E", "TXS0108E shifter",
            tuple("A1 VCCA A2 A3 A4 A5 A6 A7 A8 OE GND B8 B7 B6 B5 B4 B3 B2 VCCB B1".split()),
            "translator", supply="VCCA", supply_range=(1.4, 3.6)),
)

_GATES = {"and": all, "nand": lambda bits: not all(bits), "or": any, "nor": lambda bits: not any(bits),
          "xor": lambda bits: sum(bits) % 2, "xnor": lambda bits: sum(bits) % 2 == 0}


class LogicIC(Part):
    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._outputs = {}
        self._values, self._vcc = {}, 0.0  # what the gates gave last, and their supply then
        self._shift = self._latch = 0
        self._clock = self._latch_clock = False

    def terminal_name(self, pin):
        label = self.MODEL.pins[pin - 1]
        if label == self.MODEL.supply:
            return "VCC"
        return label if label in ("GND", "VCCB") else str(pin)

    def terminals(self):
        return {self.terminal_name(pin): {"label": f"{pin} · {label}"}
                for pin, label in enumerate(self.MODEL.pins, 1) if label != "NC"}

    def pin_drive(self, pin):
        return self._outputs.get(pin, (None, None))

    def repeats(self, name) -> str | None:
        """The output that has the level of this input at all times while the chip lets it through, as in a level shifter."""
        if not name.isdecimal():
            return None
        pin, model = int(name), self.MODEL
        if model.operation == "transceiver":
            out = 20 - pin if 2 <= pin <= 18 and pin != 10 else None
        elif model.operation == "translator":
            pairs = dict(zip((1, *range(3, 10)), (20, *range(18, 11, -1))))
            out = (pairs | {b: a for a, b in pairs.items()}).get(pin)
        elif model.operation in ("and", "or", "xor", "buffer"):
            out = next((out for out, inputs in model.channels if inputs == (pin,)), None)
        else:
            out = None
        return None if out is None else self.terminal_name(out)

    def lets_through(self, name) -> bool:
        """Whether this output drives its wire now: the chip has power and is enabled."""
        return name in self._outputs

    def _net(self, pin):
        return self.hub.nets[self.hub.term_net[(self.id, self.terminal_name(pin))]]

    def _level(self, pin):
        return self.hub.input_level(self._net(pin))

    def listens(self, pin):
        """An input that nothing drives switches its gate at random, which matters once the gate's output is wired."""
        if pin in ("VCC", "VCCB", "GND") or not self.MODEL.channels:
            return pin.isdecimal()
        gates = {out: inputs for out, inputs in self.MODEL.channels}
        return any((self.id, str(out)) in self.hub.wired and (int(pin) in inputs or self.MODEL.operation == "buffer")
                   for out, inputs in gates.items())

    def on_clock_reset(self):
        self._shift = self._latch = 0
        self._clock = self._latch_clock = False
        if self.hub:
            self._evaluate()

    def on_net(self, name, net, cycles):
        if name not in self._outputs or self.MODEL.operation == "translator":  # its own output tells it nothing new
            self._evaluate(int(name) if name.isdecimal() else None)

    def _evaluate(self, changed=None):
        """Work out the outputs. ``changed`` names the only input that is another one than before."""
        vcc = self.hub.supply_voltage(self.id, implicit=False)
        operation = self.MODEL.operation
        values = {}
        pulses = {}
        low, high = self.MODEL.supply_range
        if not self.broken and vcc >= low:
            # Above its rating a chip keeps switching until the stress model breaks it.
            values = self._levels(operation, min(vcc, high), changed)
        elif self._outputs:
            self._shift = self._latch = 0
            self._clock = self._latch_clock = False
        outputs = {}
        for pin, (level, volts) in values.items():
            name = self.terminal_name(pin)
            if isinstance(level, tuple):
                level, pulses[name] = 1, level
            outputs[name] = int(level), volts
        if outputs != self._outputs or pulses != self.pulses:
            changed = [name for name in outputs.keys() | self._outputs.keys()
                       if outputs.get(name) != self._outputs.get(name) or pulses.get(name) != self.pulses.get(name)]
            self._outputs, self.pulses = outputs, pulses
            self.hub.outputs_changed(self.id, changed)

    def _gate(self, gate, inputs):
        """The gate's output as 0 or 1, or as (duty, frequency) while a PWM signal passes it."""
        nets = [self._net(pin) for pin in inputs]
        pulsing = {net.nid: net.pwm for net in nets if net.pwm is not None}
        levels = {net.nid: self.hub.input_level(net) for net in nets if net.pwm is None}
        if not pulsing:
            return int(bool(gate([levels[net.nid] for net in nets])))
        # shortcut: two PWM inputs count as independent, use waveforms for outputs of one timer that stay in step.
        duty = sum(prod(on if state else 1 - on for state, (on, _) in zip(states, pulsing.values()))
                   for states in product((1, 0), repeat=len(pulsing))
                   if gate([(levels | dict(zip(pulsing, states)))[net.nid] for net in nets]))
        return (duty, next(iter(pulsing.values()))[1]) if 0 < duty < 1 else int(duty > 0)

    def _levels(self, operation, vcc, changed=None):
        read = self._level
        if operation in _GATES:
            if vcc != self._vcc or not self._outputs:
                changed, self._vcc = None, vcc
            before = {} if changed is None else self._values
            self._values = before | {out: (self._gate(_GATES[operation], inputs), vcc) for out, inputs in self.MODEL.channels
                                     if changed is None or changed in inputs}
            return self._values
        if operation == "buffer":
            return {out: (self._gate(any, inputs), vcc) for (out, inputs), enable in
                    zip(self.MODEL.channels, (1, 4, 10, 13)) if read(enable) == 0}
        if operation == "transceiver":
            left, right = range(2, 10), range(18, 10, -1)
            inputs, outputs = (left, right) if read(1) else (right, left)
            return {out: (self._gate(any, (pin,)), vcc) for pin, out in zip(inputs, outputs) if read(19) == 0}
        if operation == "translator":
            return self._translate(vcc)
        if operation == "shift-in":
            clock = bool(read(2) or read(15))
            if read(1) == 0:
                self._shift = sum(int(bool(read(pin))) << bit for bit, pin in enumerate((11, 12, 13, 14, 3, 4, 5, 6)))
            elif clock and not self._clock:
                self._shift = (self._shift << 1 | int(bool(read(10)))) & 255
            self._clock = clock
            return {9: (self._shift >> 7, vcc), 7: (not self._shift >> 7, vcc)}
        clock, latch = bool(read(11)), bool(read(12))
        if read(10) == 0:
            self._shift = 0
        elif clock and not self._clock:
            self._shift = (self._shift << 1 | int(bool(read(14)))) & 255
        if latch and not self._latch_clock:
            self._latch = self._shift
        self._clock, self._latch_clock = clock, latch
        outputs = {9: (self._shift >> 7, vcc)}
        if read(13) == 0:
            outputs.update({pin: ((self._latch >> bit) & 1, vcc) for bit, pin in enumerate((15, *range(1, 8)))})
        return outputs

    def _translate(self, vcca):
        vccb = min(self.hub.supply_voltage(self.id, "VCCB", implicit=False), 5.5)
        outputs = {}
        if self._level(10) == 1 and max(vcca, 1.65) <= vccb:
            for a, b in zip((1, *range(3, 10)), (20, *range(18, 11, -1))):
                left, right = (self.hub.external_drive(self.id, self.terminal_name(pin)) for pin in (a, b))
                if right is None and left is not None:
                    outputs[b] = left, vccb
                elif left is None and right is not None:
                    outputs[a] = right, vcca
        return outputs


CATALOG[DCSupply.KIND] = DCSupply
CATALOG[ACSupply.KIND] = ACSupply
for model in MODELS:
    count = len(model.pins)
    # The legs of a DIP package stand 2.54 mm apart and its two rows 7.62 mm, which is 15 and 45 px here.
    size = (168, 162) if model.operation == "translator" else (count // 2 * 15 + 12, 55)
    CATALOG[model.kind] = type(model.asset, (LogicIC,), {
        "KIND": model.kind, "LABEL": model.label, "SIZE": size, "MODEL": model,
        "FAST_SIGNALS": model.operation in ("shift-in", "shift-out"),
        # The HC4050's inputs accept signals above its own supply.
        "INPUT_MAX": 15.0 if model.kind == "ic-74hc4050" else 5.5,
    })
