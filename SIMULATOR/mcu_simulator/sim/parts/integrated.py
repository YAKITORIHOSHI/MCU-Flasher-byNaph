"""Pinouts and ideal digital behavior for the bundled IC packages."""

from dataclasses import dataclass
from functools import cached_property, partial
from itertools import product
from math import copysign, inf, prod, sin, sqrt, tau

from ..dc_load import DCLoad
from ..pinhub import AC_PHASES
from ..solver import laws
from ..transient import CLOCK_HZ
from .base import CATALOG, Part, PropDef


REACH = 1e-5  # volts beyond a threshold at which a chip acts, so that rounding does not send it back and forth
OVERLOAD_SECONDS = 1.5  # keeps the warning readable, since a motor starts in a tenth of a second


class DCSupply(Part):
    KIND = "dc-supply"
    CALM = True
    GIVES = STACKS = True
    grounded, floats = True, False  # set by the hub: whether its minus is a ground, and whether it only holds its own two terminals apart
    LABEL = "DC power supply"
    SIZE = (177, 180)
    SOURCE = "V+"  # the net that it holds
    voltage = PropDef("float", 5.0, "Voltage setpoint (V)", minimum=0, maximum=60, step=.1)
    current_limit = PropDef("float", 20.0, "Current limit (A)", minimum=0, maximum=20, step=.001)
    power_limit = PropDef("float", 300.0, "Power limit (W)", minimum=0, maximum=300, step=.01)
    enabled = PropDef("bool", True, "Output enabled")

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._load, self._known, self._cores = DCLoad(pid, (), {}), {}, {}
        self._load_conductance = 0.0
        self.output_voltage = self.measured = None  # what the meters read there last
        self.on_clock_reset()
        self.on_prop(None, None)

    def on_clock_reset(self):
        self.peak = 0.0  # the highest current since Play, or since the output went on
        self.wanted, self.lowest, self.warning = 0.0, 0.0, 0.0  # of the warning that shows, and its seconds left

    def tick(self, dt, cycles):
        if self.warning and self.mode not in ("CC", "CP"):
            self.warning = max(0.0, self.warning - dt)

    def terminals(self):
        return {"V+": {"label": "Positive output", "rail": True},
                "GND": {"label": "Negative output (ground)", "ground": True}}

    # What `sim/power.py` asks every supply for, also a regulator of `analog.py`.
    @property
    def is_on(self) -> bool:
        return self.props["enabled"]

    @property
    def setpoint(self) -> float:
        return self.props["voltage"]

    @property
    def most_amps(self) -> float:
        return self.props["current_limit"]

    def spec(self):
        return f"{self.props['voltage']:g} V"

    def pin_drive(self, pin):
        if pin == "GND":
            return 0 if self.grounded else None, None
        if self.output_voltage is not None and not self.floats:
            return int(self.output_voltage > 0), self.output_voltage
        return None, None

    def conductors(self):
        return (("GND", "V+", .02, -self.output_voltage),) if self.floats and self.output_voltage is not None else ()

    def refresh_load(self, parts):
        self._load = DCLoad(self.id, parts, self.hub.term_net, behind=self.hub.loads_behind(), cores=self._cores).among(self._known)
        self.on_prop(None, None)

    def set_load_conductance(self, conductance):
        if conductance != self._load_conductance:
            self._load_conductance = conductance
            self.on_prop(None, None)

    def on_prop(self, name, value):
        previous = self.output_voltage
        if self.props["enabled"] and self.live:
            self.output_voltage, self.amps, self.mode, wanted = self._load.limit(
                self.props["voltage"], self.props["current_limit"], self.props["power_limit"], self._load_conductance)
            self.peak = max(self.peak, self.amps)
            if self.mode in ("CC", "CP"):
                if not self.warning:
                    self.wanted, self.lowest = 0.0, inf
                self.wanted, self.lowest = max(self.wanted, wanted), min(self.lowest, self.output_voltage)
                self.warning = OVERLOAD_SECONDS
        else:
            self.output_voltage, self.amps, self.mode, self.measured = None, 0.0, "", None
            self.on_clock_reset()
        if self.hub and name == "enabled":
            # What feeds the net now comes first, so a board with USB takes over before a display there sees a gap.
            self.hub.load_changed()
        if self.hub and self.output_voltage != previous:
            self.hub.stale = True
            if not self.floats:
                self.hub.outputs_changed(self.id, ("V+",))
            elif (previous is None) != (self.output_voltage is None):
                self.hub.conductors_changed()
            else:
                self.hub.resistance_changed(self.id)

    @property
    def gives(self) -> float:
        """The amperes that leave it now."""
        paths = self.hub.part_branches.get(self.id) if self.floats and self.live else None
        # shortcut: its limit only sees what lies between its own two terminals, and not a load across two supplies.
        return paths[0].means[1] if paths else self.amps

    def alert(self):
        """What the map says beside it while the circuit asks for more than it may give."""
        volts, amps, watts = (self.props[name] for name in ("voltage", "current_limit", "power_limit"))
        asks = f"{self.wanted:.2f} A" if self.wanted < inf else "a short circuit"
        most = min(((amps, f"{amps:g} A"), (watts / volts if volts else inf, f"{watts:g} W")))[1]
        return (f"Over the {most} limit · needs {asks}",
                f"At {volts:g} V the circuit asks for {asks}, and this supply is set to give {most} at most. "
                f"So its voltage fell to {self.lowest:.1f} V. Raise the limit, or take a load off.", False)

    def state(self):
        volts = self.output_voltage or 0.0
        amps = self.measured.amps if self.measured and self.mode == "CV" else self.gives  # also what a capacitor takes
        return {"volts": volts, "amps": amps, "watts": None if amps is None else volts * amps, "peak": max(self.peak, amps or 0.0),
                "mode": self.mode, "enabled": self.props["enabled"],
                "settings": (self.props["voltage"], self.props["current_limit"], self.props["power_limit"])}


MOST_STEPS = 8  # of a wave, in one tick


class ACSupply(Part):
    """A bench supply for alternating current. Its output swings through zero, so half of the time it is negative."""
    KIND = "ac-supply"
    GIVES = True
    LABEL = "AC power supply"
    SIZE = DCSupply.SIZE
    SOURCE = "V~"
    wave = None  # a function generator's, once that is too fast to go through its steps
    voltage = PropDef("float", 12.0, "Voltage (V RMS)", minimum=0, maximum=250, step=.1)
    frequency = PropDef("float", 60.0, "Frequency (Hz)", minimum=1, maximum=400, step=1)
    current_limit = PropDef("float", 2.0, "Current limit (A RMS)", minimum=0, maximum=10, step=.01)
    enabled = PropDef("bool", True, "Output enabled")
    is_on = DCSupply.is_on
    SINE = tuple(sqrt(2) * sin(tau * (step + .5) / AC_PHASES) for step in range(AC_PHASES))

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._loads, self._known, self._cores = (DCLoad(pid, (), {}), DCLoad(pid, (), {})), ({}, {}), {}
        self._angle = 0.0  # cycles since the output was switched on
        self._swept = 0
        self.phase = 0
        self.ordered = True  # whether its steps come at their own time
        self.levels, self.measured = (), None  # the volts in each step of a cycle, and what the meters read there last
        self._amps = None  # the same for the amperes that the loads would take without their capacitors
        self.on_prop(None, None)

    def terminals(self):
        return {"V~": {"label": "L (alternating output)", "rail": True, "ac": True},
                "GND": {"label": "N (return)", "ground": True}}

    def spec(self):
        return f"{self.props['voltage']:g} V, {self.props['frequency']:g} Hz"

    def pin_drive(self, pin):
        if pin == "GND":
            return 0, None
        if self.levels:
            volts = self.levels[self.phase]
            return int(volts > 0), volts
        return None, None

    def refresh_load(self, parts):
        line, neutral = (self.hub.term_net.get((self.id, pin)) for pin in ("V~", "GND"))
        parts = tuple(parts)
        self._loads = tuple(DCLoad(self.id, parts, self.hub.term_net, rail=rail, behind=self.hub.loads_behind(), cores=self._cores,
                                   hertz=self.props["frequency"]).among(known)
                            for rail, known in zip(((line, neutral), (neutral, line)), self._known))
        self.on_prop(None, None)

    def on_prop(self, name, value):
        previous = self.levels
        self.levels, self._amps, self.mode = (), None, ""
        if self.props["enabled"] and self.live:
            targets = self._targets
            self.mode = "AC"
            # The current limit cuts both halves of the wave at one height each. So two circuits are solved here and not 40.
            most = [load.most_volts(max(targets), self._peak_amps) for load in self._loads]
            self.levels = tuple(round(copysign(min(abs(target), most[target < 0]), target), 6) for target in targets)
            if min(most) < max(targets):
                self.mode = "CC"
        else:
            self.measured = None
        if self.hub and name in ("enabled", "frequency"):  # a coil takes less from a faster wave
            self.hub.load_changed()
        if self.hub and self.levels != previous:
            self.hub.stale = True
            self.hub.outputs_changed(self.id, (self.SOURCE,))

    @property
    def lasts(self) -> float:
        """How many cycles of the clock each of its steps takes."""
        return CLOCK_HZ / (AC_PHASES * self.props["frequency"])

    @property
    def rise(self) -> float:
        """How many volts it gains in a cycle of the clock on the way to its next step."""
        levels = self.levels
        return (levels[(self.phase + 1) % AC_PHASES] - levels[self.phase]) * AC_PHASES * self.props["frequency"] / CLOCK_HZ if levels else 0.0

    def _step(self, target) -> tuple:
        return self._loads[target < 0].limit(abs(target), self._peak_amps, inf)

    @property
    def waves(self) -> tuple:
        """(volts, amps) in each step of a cycle."""
        if self.levels and self._amps is None:
            self._amps = tuple(self._step(target)[1] for target in self._targets)
        return tuple(zip(self.levels, self._amps or ()))

    @property
    def _targets(self) -> tuple:
        """The volts that each step of a cycle asks for."""
        return tuple(unit * self.props["voltage"] for unit in self.SINE)

    @property
    def _peak_amps(self) -> float:
        return self.props["current_limit"] * sqrt(2)

    @property
    def peak(self) -> float:
        return max(map(abs, self.levels), default=0.0)

    def on_clock_reset(self):
        self._angle, self.phase = 0.0, 0

    def due(self, dt, cycles) -> list:
        """The steps of its wave that came in this time: [(cycle, what to do), ...]. `sim/engine.py` takes those of all supplies in turn."""
        if not self.levels:
            return []
        angle = self._angle + dt * self.props["frequency"]
        first, last = int(self._angle * AC_PHASES) + 1, int(angle * AC_PHASES)
        steps = range(max(first, last + 1 - 10 * AC_PHASES), last + 1)
        behind = CLOCK_HZ / (AC_PHASES * self.props["frequency"])
        if len(steps) > MOST_STEPS and not self.hub.charges:
            # Only a capacitor needs a fast wave in order. For the rest a few steps at a time keep all of them known.
            steps = *range(self._swept, self._swept + MOST_STEPS - 1), last
            self._swept = (self._swept + MOST_STEPS - 1) % AC_PHASES
            behind = 0
        self.ordered = behind > 0
        self._angle = angle % 1.0
        return [(round(cycles - (angle * AC_PHASES - step) * behind), partial(self._go, step % AC_PHASES)) for step in steps]

    def _go(self, phase):
        if self.levels:
            self.phase = phase
            self.hub.swing(self)

    def state(self):
        volts = sqrt(sum(volts ** 2 for volts in self.levels) / AC_PHASES)
        if self.measured and self.mode == "AC":
            amps, watts = self.measured.amps, self.measured.watts  # with what a capacitor takes in short pulses
        else:
            amps, watts = sqrt(sum(amps ** 2 for _, amps in self.waves) / AC_PHASES), sum(abs(v) * a for v, a in self.waves) / AC_PHASES
        return {"volts": round(volts, 4), "amps": round(amps, 6), "watts": watts,
                "hertz": self.props["frequency"], "mode": self.mode, "enabled": self.props["enabled"],
                "settings": self._settings}

    @property
    def _settings(self) -> tuple:
        return self.props["voltage"], self.props["frequency"], self.props["current_limit"]


SUPPLIES = (DCSupply, ACSupply)


# Typical input thresholds of Nexperia's data sheets, at 4.5 V. Two with a Schmitt trigger wait for much more, so a slow voltage
# switches them once and one of them oscillates with a resistor and a capacitor.
HC, SCHMITT, HCT, LVC, BIPOLAR = (2.1 / 4.5, 2.4 / 4.5), (1.4 / 4.5, 2.38 / 4.5), (1.2, 1.6), (.42, .48), (1.9, 2.2)


@dataclass(frozen=True)
class ICModel:
    asset: str
    label: str
    pins: tuple[str, ...]
    operation: str
    channels: tuple = ()
    supply: str | None = "VCC"
    supply_range: tuple[float, float] = (2.0, 6.0)
    burns: float = 7.0  # volts at its supply, the absolute maximum of its data sheet
    takes: tuple[float, float] | None = None  # volts that an input stands whatever the supply is, and those that break it
    ground: str = "GND"
    most_amps: float | None = .025  # what one output stands
    own: tuple[float, float] = (0.0, 0.0)  # amperes that it takes for itself, and how much more for each volt. CMOS takes none
    turns: tuple[float, float] = HC  # where an input that was HIGH reads LOW, and one that was LOW reads HIGH, as shares of the supply
    ttl: bool = False  # or in volts

    @property
    def kind(self):
        return "ic-" + self.asset.rsplit("_", 1)[-1].lower()


def _gate(asset, label, operation, channels, *, count=14, vcc=None, ground=None, turns=HC, takes=None):
    pins = ["NC"] * count
    pins[(vcc or count) - 1] = "VCC"
    pins[(ground or count // 2) - 1] = "GND"
    for index, (output, inputs) in enumerate(channels, 1):
        pins[output - 1] = f"{index}Y"
        for offset, pin in enumerate(inputs):
            pins[pin - 1] = f"{index}{chr(ord('A') + offset)}"
    return ICModel(asset, label, tuple(pins), operation, channels, turns=turns, takes=takes)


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
    _gate("NAND_SCHMITT_74HC132", "74HC132 NAND", "nand", _QUAD, turns=SCHMITT),
    _gate("NOR_74HC02", "74HC02 NOR", "nor", ((1, (2, 3)), (4, (5, 6)), (10, (8, 9)), (13, (11, 12)))),
    _gate("NOR3_74HC27", "74HC27 NOR", "nor", _TRIPLE),
    _gate("NOR4_74HC4002", "74HC4002 NOR", "nor", ((1, (2, 3, 4, 5)), (13, (9, 10, 11, 12)))),
    _gate("NOT_74HC04", "74HC04 NOT", "nor", _HEX),
    _gate("NOT_SCHMITT_74HC14", "74HC14 NOT", "nor", _HEX, turns=SCHMITT),
    _gate("OR_74HC32", "74HC32 OR", "or", _QUAD),
    _gate("OR3_74HC4075", "74HC4075 OR", "or", ((6, (3, 4, 5)), (9, (1, 2, 8)), (10, (11, 12, 13)))),
    _gate("XOR_74HC86", "74HC86 XOR", "xor", _QUAD),
    _gate("XNOR_74HC7266", "74HC7266 XNOR", "xnor", ((3, (1, 2)), (4, (5, 6)), (10, (8, 9)), (11, (12, 13)))),
    _gate("LEVEL_IN_74HC4050", "74HC4050 buffer", "or", ((2, (3,)), (4, (5,)), (6, (7,)),
          (10, (9,)), (12, (11,)), (15, (14,))), count=16, vcc=1, takes=(15.0, 16.0)),
    ICModel("BUFFER_74HC125", "74HC125 buffer", tuple("/1OE 1A 1Y /2OE 2A 2Y GND 3Y 3A /3OE 4Y 4A /4OE VCC".split()),
            "buffer", _BUFFER, most_amps=.035),
    ICModel("LEVEL_OUT_74AHCT125", "74AHCT125 buffer", tuple("/1OE 1A 1Y /2OE 2A 2Y GND 3Y 3A /3OE 4Y 4A /4OE VCC".split()),
            "buffer", _BUFFER, supply_range=(4.5, 5.5), turns=HCT, ttl=True, takes=(5.5, 7.0)),
    ICModel("LEVEL_IN_74LVC245", "74LVC245 transceiver", tuple(_TRANSCEIVER), "transceiver", supply_range=(1.65, 3.6), burns=6.5, takes=(5.5, 6.5),
            most_amps=.05, turns=LVC),
    ICModel("LEVEL_OUT_74HCT245", "74HCT245 transceiver", tuple(_TRANSCEIVER), "transceiver", supply_range=(4.5, 5.5), most_amps=.035,
            turns=HCT, ttl=True),
    ICModel("REGISTER_IN_74HC165", "74HC165 register", tuple("/PL CP D4 D5 D6 D7 /Q7 GND Q7 DS D0 D1 D2 D3 /CE VCC".split()), "shift-in"),
    ICModel("REGISTER_OUT_74HC595", "74HC595 register", tuple("QB QC QD QE QF QG QH GND QH′ /SRCLR SRCLK RCLK /OE SER QA VCC".split()), "shift-out",
            most_amps=.035),
    ICModel("LEVEL_BIDIR_TXS0108E", "TXS0108E shifter",
            tuple("A1 VCCA A2 A3 A4 A5 A6 A7 A8 OE GND B8 B7 B6 B5 B4 B3 B2 VCCB B1".split()),
            "translator", supply="VCCA", supply_range=(1.4, 3.6), burns=4.6, most_amps=.05),
    ICModel("FLIPFLOP_74HC73", "74HC73 JK flip-flop", tuple("/1CP /1R 1K VCC /2CP /2R 2J /2Q 2Q 2K GND 1Q /1Q 1J".split()), "jk"),
    ICModel("FLIPFLOP_74HC74", "74HC74 D flip-flop", tuple("/1R 1D 1CP /1S 1Q /1Q GND /2Q 2Q /2S 2CP 2D /2R VCC".split()), "dff"),
    ICModel("LATCH_74HC75", "74HC75 latch", tuple("/1Q 1D 2D E34 VCC 3D 4D /4Q 4Q 3Q /3Q GND E12 /2Q 2Q 1Q".split()), "transparent"),
    ICModel("COUNTER_74HC93", "74HC93 counter", tuple("/CPB MR1 MR2 NC VCC NC NC QC QB GND QD QA NC /CPA".split()), "binary"),
    ICModel("ADDER_74HC283", "74HC283 adder", tuple("S2 B2 A2 S1 A1 B1 CIN GND COUT S4 B4 A4 S3 A3 B3 VCC".split()), "adder"),
    ICModel("COUNTER_74HC4017", "74HC4017 counter", tuple("Q5 Q1 Q0 Q2 Q6 Q7 Q3 GND Q8 Q4 Q9 CO /CE CP MR VCC".split()), "decade"),
    ICModel("DECODER_CD4511", "CD4511 decoder", tuple("B C /LT /BL LE D A VSS e d c b a g f VDD".split()), "segments",
            supply="VDD", supply_range=(3.0, 18.0), burns=20.0, ground="VSS"),
    ICModel("DRIVER_L293D", "L293D motor driver",
            tuple("EN12 IN1 OUT1 GND GND OUT2 IN2 VCC2 EN34 IN3 OUT3 GND GND OUT4 IN4 VCC1".split()), "bridge",
            supply="VCC1", supply_range=(4.5, 36.0), burns=36.0, takes=(7.0, 7.5), most_amps=.6, turns=BIPOLAR, ttl=True),
)

_GATES = {"and": all, "nand": lambda bits: not all(bits), "or": any, "nor": lambda bits: not any(bits),
          "xor": lambda bits: sum(bits) % 2, "xnor": lambda bits: sum(bits) % 2 == 0}


class LogicIC(Part):
    WATCHES = True

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._read = {}  # input: how it read last
        self._outputs = {}
        self._values, self._vcc = {}, 0.0  # what the gates gave last, and their supply then
        self._forget()

    @property
    def supply_volts(self) -> float:
        return self.hub.supply_voltage(self.id, implicit=False)

    def load_amps(self, volts):
        fixed, more = self.MODEL.own
        return max(0.0, fixed + more * volts) if volts >= self.MODEL.supply_range[0] else 0.0

    def _forget(self):
        """What a chip knows is gone without its supply."""
        self._shift = self._latch = self._count = 0
        self._bits, self._clocks, self._read = {}, {}, {}

    def terminal_name(self, pin):
        pins = self.MODEL.pins
        label = pins[pin - 1]
        if label == self.MODEL.supply:
            return "VCC"
        if label == self.MODEL.ground and pins.index(label) == pin - 1:
            return "GND"
        return label if label in ("VCCB", "VCC2", "SDA", "SCL") else str(pin)

    def terminals(self):
        return {self.terminal_name(pin): {"label": f"{pin} · {label}"}
                for pin, label in enumerate(self.MODEL.pins, 1) if label != "NC"}

    def internal_connections(self):
        first, *more = [pin for pin, label in enumerate(self.MODEL.pins, 1) if label == self.MODEL.ground] or [0]
        return tuple((self.terminal_name(first), self.terminal_name(pin)) for pin in more)

    def feeds(self, pin) -> str:
        """The supply pin that an output gets its current from."""
        return "VCC2" if pin in self.INNER else "VCC"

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
        """How an input reads. Between its two thresholds it stays as it was."""
        net = self._net(pin)
        if net.loose is not None or net.pwm is not None:
            return self.hub.input_level(net)
        steady = net.source is not None and net.phase is None and net.wave is None
        volts = net.source if steady else self.hub.volts_now((self.id, self.terminal_name(pin)))
        self._read[pin] = level = int(volts > self._turns_at(self._read.get(pin, 0)))
        return level

    def _turns_at(self, level) -> float:
        """The voltage at which an input that reads this now reads something else."""
        low, high = self.MODEL.turns
        return (low if level else high) * (1.0 if self.MODEL.ttl else self.hub.supply_voltage(self.id, implicit=False))

    @cached_property
    def _inputs(self) -> tuple:
        found = {pin: None for _, inputs in self.MODEL.channels for pin in inputs} if self.MODEL.operation in _GATES else {
            pin: None for pin in range(1, len(self.MODEL.pins) + 1) if self.terminal_name(pin).isdecimal() and self.MODEL.pins[pin - 1] != "NC"}
        return tuple(found)

    def compares(self):
        return tuple((str(pin),) for pin in self._inputs)

    def watches(self):
        """Its inputs behind a resistor and a capacitor. All others only change at once, and then it hears of it anyway."""
        for pin in self._inputs:
            if self.hub.remembers((self.id, str(pin))):
                level = self._read.get(pin, 0)
                yield str(pin), None, 0.0, self._turns_at(level) + (-REACH if level else REACH), -1 if level else 1

    def listens(self, pin):
        """An input that nothing drives switches its gate at random, which matters once the gate's output is wired."""
        if pin in ("VCC", "VCCB", "GND") or not self.MODEL.channels:
            return pin.isdecimal()
        gates = {out: inputs for out, inputs in self.MODEL.channels}
        return any((self.id, str(out)) in self.hub.wired and (int(pin) in inputs or self.MODEL.operation == "buffer")
                   for out, inputs in gates.items())

    def _rose(self, pin, level) -> bool:
        """Whether a clock went from LOW to HIGH since the last look. The first look after power-on counts nothing."""
        before, self._clocks[pin] = self._clocks.get(pin, level), level
        return bool(level and not before)

    def on_power_up(self):
        """Everything around the chip has its level now. What it took for a clock on the way there does not count."""
        self._forget()
        self._evaluate()

    def on_clock_reset(self):
        self._forget()
        if self.hub:
            self._evaluate()

    def on_net(self, name, net, cycles):
        if name not in self._outputs:  # its own output tells it nothing new
            self._evaluate(int(name) if name.isdecimal() else None)

    def _evaluate(self, changed=None):
        """Work out the outputs. ``changed`` names the only input that is another one than before."""
        vcc = self.hub.supply_voltage(self.id, implicit=False)
        operation = self.MODEL.operation
        values = {}
        pulses = {}
        if not self.broken and vcc >= self.MODEL.supply_range[0]:
            # Above its rating a chip keeps switching until the stress model breaks it.
            values = self._levels(operation, min(vcc, self.MODEL.burns), changed)
        elif self._outputs:
            self._forget()
        outputs = {}
        for pin, (level, volts) in values.items():
            name = self.terminal_name(pin)
            if isinstance(level, tuple):
                level, pulses[name] = 1, level
            outputs[name] = int(level), volts
        self._give(outputs, pulses)

    def _give(self, outputs, pulses=None, switches=None):
        """Put new outputs on the nets, and turn the transistors of open outputs."""
        pulses = pulses or {}
        changed = [name for name in outputs.keys() | self._outputs.keys()
                   if outputs.get(name) != self._outputs.get(name) or pulses.get(name) != self.pulses.get(name)]
        self._outputs, self.pulses = outputs, pulses
        if changed or switches:
            self.hub.outputs_changed(self.id, changed, switches)

    def _gate(self, gate, inputs):
        """The gate's output as 0 or 1, or as (duty, frequency) while a PWM signal passes it."""
        nets = [self._net(pin) for pin in inputs]
        pulsing = {net.nid: net.pwm for net in nets if net.pwm is not None}
        levels = {net.nid: self._level(pin) for net, pin in zip(nets, inputs) if net.pwm is None}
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
        if operation == "shift-in":
            clocked = self._rose(2, read(2) or read(15))
            if read(1) == 0:
                self._shift = sum(int(bool(read(pin))) << bit for bit, pin in enumerate((11, 12, 13, 14, 3, 4, 5, 6)))
            elif clocked:
                self._shift = (self._shift << 1 | int(bool(read(10)))) & 255
            return {9: (self._shift >> 7, vcc), 7: (not self._shift >> 7, vcc)}
        if operation != "shift-out":
            return {pin: (level, vcc - .7 if operation == "segments" else vcc)
                    for pin, level in getattr(self, f"_{operation}")(read).items()}
        clocked = self._rose(11, read(11))
        if self._rose(12, read(12)):
            self._latch = self._shift  # with both clocks on one wire it takes what was there before
        if read(10) == 0:
            self._shift = 0
        elif clocked:
            self._shift = (self._shift << 1 | int(bool(read(14)))) & 255
        outputs = {9: (self._shift >> 7, vcc)}
        if read(13) == 0:
            outputs.update({pin: ((self._latch >> bit) & 1, vcc) for bit, pin in enumerate((15, *range(1, 8)))})
        return outputs

    def _jk(self, read):
        for clock, reset, j, k, q in (1, 2, 14, 3, 12), (5, 6, 7, 10, 9):
            state = self._bits.get(q, 0)
            if self._rose(clock, not read(clock)):
                state = int(not read(k)) if state else read(j)
            self._bits[q] = state if read(reset) else 0
        return self._bits | {13: not self._bits[12], 8: not self._bits[9]}

    def _dff(self, read):
        found = {}
        for data, clock, place, clear, q, inverted in (2, 3, 4, 1, 5, 6), (12, 11, 10, 13, 9, 8):
            state = read(data) if self._rose(clock, read(clock)) else self._bits.get(q, 0)
            self._bits[q] = state = 1 if not read(place) else state if read(clear) else 0
            found |= {q: state, inverted: not read(clear) or not state}  # both are HIGH while both inputs hold it
        return found

    def _transparent(self, read):
        for data, enable, q in (2, 13, 16), (3, 13, 15), (6, 4, 10), (7, 4, 9):
            if read(enable) or q not in self._bits:
                self._bits[q] = read(data) if read(enable) else 0
        return self._bits | {inverted: not self._bits[q] for q, inverted in ((16, 1), (15, 14), (10, 11), (9, 8))}

    def _binary(self, read):
        """One bit and three bits, each with a clock of its own. A wire from QA to /CPB makes four of them."""
        first, rest = self._bits.get("A", 0), self._bits.get("BCD", 0)
        first ^= self._rose(14, not read(14))
        rest = (rest + self._rose(1, not read(1))) % 8
        if read(2) and read(3):
            first = rest = 0
        self._bits = {"A": first, "BCD": rest}
        return {12: first, 9: rest & 1, 8: rest >> 1 & 1, 11: rest >> 2}

    def _adder(self, read):
        total = read(7) + sum(read(a) + read(b) << bit for bit, (a, b) in enumerate(((5, 6), (3, 2), (14, 15), (12, 11))))
        return {pin: total >> bit & 1 for bit, pin in enumerate((4, 1, 13, 10, 9))}

    def _decade(self, read):
        self._count = 0 if read(15) else (self._count + self._rose(14, read(14) and not read(13))) % 10
        return {pin: number == self._count for number, pin in enumerate((3, 2, 4, 7, 10, 1, 5, 6, 9, 11))} | {12: self._count < 5}

    # The segments a to g of each digit. This chip leaves the tails of 6 and 9 out, and shows nothing above 9.
    DIGITS = "1111110 0110000 1101101 1111001 0110011 1011011 0011111 1110000 1111111 1110011".split()

    def _segments(self, read):
        if not read(5):
            self._count = sum(read(pin) << bit for bit, pin in enumerate((7, 1, 2, 6)))
        shown = self.DIGITS[self._count] if read(4) and self._count < 10 else "0" * 7
        return {pin: int(on) for pin, on in zip((13, 12, 11, 10, 9, 15, 14), shown if read(3) else "1" * 7)}


class TranslatorIC(LogicIC):
    """The TXS0108E. Every wire has a pull-up of 4 kΩ to the supply of its side, and 40 kΩ while it is LOW. So its outputs are weak,
    and a LOW on one side pulls the other one down through a transistor. The side that something else drives leads."""
    CHANNELS = tuple(zip((1, *range(3, 10)), (20, *range(18, 11, -1))))  # pin on side A, pin on side B
    SIDES = "VCC", "VCCB"
    HOLDS_OHMS, HELPS_OHMS, LOW_OHMS = 40_000.0, 1 / (1 / 4000.0 - 1 / 40_000.0), 400.0  # the first two together make 4 kΩ
    TURNS = .3, .4  # shares of a side's supply where it reads LOW, and HIGH again

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.on = False
        self._leads = [None] * len(self.CHANNELS)  # the side of each wire that the other one follows
        self.switches = dict.fromkeys(range(6 * len(self.CHANNELS)), 0)

    def conductors(self):
        return tuple(path for pair in self.CHANNELS for supply, pin in zip(self.SIDES, pair) for path in (
            (supply, str(pin), self.HOLDS_OHMS, 0.0), (supply, str(pin), self.HELPS_OHMS, 0.0), (str(pin), "GND", self.LOW_OHMS, 0.0)))

    def lets_through(self, name) -> bool:
        return self.on

    def listens(self, pin):
        return pin.isdecimal()

    def watches(self):
        return ()

    def shows(self, pin):
        for lead, pair in zip(self._leads, self.CHANNELS):
            if lead is not None and pin == str(pair[1 - lead]):
                level = self._reads(pair[lead], lead)
                return (1, level) if isinstance(level, tuple) else (level, None)
        return None, None

    def _supply(self, side) -> float:
        return self.hub.supply_voltage(self.id, self.SIDES[side], implicit=False)

    def _reads(self, pin, side):
        """0, 1, or the (duty, frequency) of a PWM signal."""
        if (pwm := self._net(pin).pwm) is not None:
            return pwm
        volts = self.hub.volts_now((self.id, str(pin)))
        self._read[pin] = level = int(volts > self.TURNS[not self._read.get(pin, 1)] * self._supply(side))
        return level

    def _leader(self, number):
        pair = self.CHANNELS[number]
        held = [self._net(pin).source is not None for pin in pair]
        if any(held):
            return None if all(held) else held.index(True)
        reads = [self._reads(pin, side) for side, pin in enumerate(pair)]
        if (lead := self._leads[number]) is not None and reads[lead] != 1:
            return lead
        # What the chip itself pulls down says nothing. It lets go first, and hears then what is left.
        return next((side for side in (0, 1) if reads[side] != 1 and not self.switches[6 * number + 3 * side + 2]), None)

    def _evaluate(self, changed=None):
        """``changed`` names the only pin that has another level than before, so the other wires stay as they are."""
        alone = next((number for number, pair in enumerate(self.CHANNELS) if changed in pair), None) if self.on else None
        if alone is None:
            volts_a, volts_b = 0.0 if self.broken else self._supply(0), self._supply(1)
            self.on = volts_a >= self.MODEL.supply_range[0] and max(volts_a, 1.65) <= volts_b and self._level(10) == 1
            if not self.on:
                self._forget()
        switches = {}
        for number in range(len(self.CHANNELS)) if alone is None else (alone,):
            self._leads[number] = lead = self._leader(number) if self.on else None
            level = 1 if lead is None else self._reads(self.CHANNELS[number][lead], lead)
            low = (1 - level[0], level[1]) if isinstance(level, tuple) else 1 - level
            for side in 0, 1:
                switches |= dict(enumerate((int(self.on), int(self.on and low != 1), low if lead == 1 - side else 0), 6 * number + 3 * side))
        self._give({}, switches=switches)


class BridgeIC(LogicIC):
    """The L293D. Its transistors keep about a volt each to themselves, on the way in and on the way out, and more with more
    current. Without its enable pin they let go, and only its four pairs of diodes hold what a motor gives back."""
    CHANNELS = (1, 2, 3), (1, 7, 6), (9, 10, 11), (9, 15, 14)  # enable, input, output
    INNER = {f"drive{out}": {} for _, _, out in CHANNELS}
    HIGH_LOSS, LOW_LOSS, DIODE = laws.simple_diode(.775, .6), laws.simple_diode(.515, .7), laws.simple_diode(.8, .8)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.switches = dict.fromkeys(range(2 * len(self.CHANNELS)), 0)

    def conductors(self):
        return (*(path for _, _, out in self.CHANNELS for path in (
                    (f"drive{out}", str(out), 1.0, self.HIGH_LOSS), (str(out), f"drive{out}", 1.0, self.LOW_LOSS))),
                *(path for _, _, out in self.CHANNELS for path in (
                    (str(out), "VCC2", 1.0, self.DIODE), ("GND", str(out), 1.0, self.DIODE))))

    def lets_through(self, name) -> bool:
        return f"drive{name}" in self._outputs

    def load_amps(self, volts):
        """The datasheet's typical supply current of its logic side: 8 mA while it lets go, 13 mA with all HIGH, 35 with all LOW."""
        if volts < self.MODEL.supply_range[0]:
            return 0.0
        return .008 + sum(.00125 if level else .00675 for level, _ in self._outputs.values())

    def shows(self, pin):
        return super().shows(f"drive{pin}")

    def tied(self, inner):
        level, _ = self.pin_drive(inner)
        return None if level is None else "VCC2" if level else "GND"

    def on_net(self, name, net, cycles):
        if name not in ("3", "6", "11", "14"):
            self._evaluate()

    def on_rewire(self):
        self._evaluate()

    def _evaluate(self, changed=None):
        low, _ = self.MODEL.supply_range
        works = not self.broken and self.hub.supply_voltage(self.id, implicit=False) >= low
        volts, outputs, pulses, switches = self.hub.supply_voltage(self.id, "VCC2", implicit=False) if works else 0.0, {}, {}, {}
        for number, (enable, pin, out) in enumerate(self.CHANNELS):
            on = (self._net(enable).pwm or int(bool(self._level(enable)))) if volts else 0
            switches[2 * number] = switches[2 * number + 1] = on
            if on:
                level = self._gate(all, (pin,))
                if isinstance(level, tuple):
                    level, pulses[f"drive{out}"] = 1, level
                outputs[f"drive{out}"] = level, volts
        self._give(outputs, pulses, switches)


CATALOG[DCSupply.KIND] = DCSupply
CATALOG[ACSupply.KIND] = ACSupply
for model in MODELS:
    count = len(model.pins)
    # The legs of a DIP package stand 2.54 mm apart and its two rows 7.62 mm, which is 15 and 45 px here.
    size = (168, 162) if model.operation == "translator" else (count // 2 * 15 + 12, 55)
    CATALOG[model.kind] = type(model.asset, ({"bridge": BridgeIC, "translator": TranslatorIC}.get(model.operation, LogicIC),), {
        "KIND": model.kind, "LABEL": model.label, "SIZE": size, "MODEL": model,
        "FAST_SIGNALS": model.operation in ("shift-in", "shift-out"),
    })
