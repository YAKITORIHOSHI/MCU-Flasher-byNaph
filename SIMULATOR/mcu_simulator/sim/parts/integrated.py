"""Pinouts and ideal digital behavior for the bundled IC packages."""

from dataclasses import dataclass

from ..dc_load import DCLoad
from .base import CATALOG, Part, PropDef


class DCSupply(Part):
    KIND = "dc-supply"
    LABEL = "DC power supply"
    SIZE = (150, 152)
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

    def pin_drive(self, pin):
        if pin == "GND":
            return 0, None
        if self.output_voltage is not None:
            return int(self.output_voltage > 0), self.output_voltage
        return None, None

    def refresh_load(self, parts):
        self._load = DCLoad(self.id, parts, self.hub.term_net)
        self.on_prop(None, None)

    def set_load_conductance(self, conductance):
        if conductance != self._load_conductance:
            self._load_conductance = conductance
            self.on_prop(None, None)

    def node_voltages(self):
        return self._load.node_voltages(self.output_voltage) if self.output_voltage else {}

    def on_prop(self, name, value):
        previous = self.output_voltage
        if self.props["enabled"] and self.live:
            self.output_voltage, self.amps, self.mode = self._load.limit(
                self.props["voltage"], self.props["current_limit"], self.props["power_limit"], self._load_conductance)
        else:
            self.output_voltage, self.amps, self.mode = None, 0.0, ""
        if self.hub and self.output_voltage != previous:
            self.hub.outputs_changed(self.id, ("V+",))

    def state(self):
        volts = self.output_voltage or 0.0
        return {"volts": volts, "amps": self.amps, "watts": None if self.amps is None else volts * self.amps,
                "mode": self.mode, "enabled": self.props["enabled"],
                "settings": (self.props["voltage"], self.props["current_limit"], self.props["power_limit"])}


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
    _gate("OR3_74HC4075", "74HC4075 OR", "or", _TRIPLE),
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

    def _level(self, pin):
        net = self.hub.nets.get(self.hub.term_net.get((self.id, self.terminal_name(pin))))
        return net.level if net and not net.shorted else None

    def on_clock_reset(self):
        self._shift = self._latch = 0
        self._clock = self._latch_clock = False
        if self.hub:
            self._evaluate()

    def on_net(self, name, net, cycles):
        self._evaluate()

    def _evaluate(self):
        vcc = self.hub.supply_voltage(self.id, implicit=False)
        operation = self.MODEL.operation
        values = {}
        low, high = self.MODEL.supply_range
        if not self.broken and vcc >= low:
            # Above its rating a chip keeps switching until the stress model breaks it.
            values = self._levels(operation, min(vcc, high))
        elif self._outputs:
            self._shift = self._latch = 0
            self._clock = self._latch_clock = False
        outputs = {self.terminal_name(pin): (int(level), volts) for pin, (level, volts) in values.items()}
        if outputs != self._outputs:
            changed = outputs.keys() | self._outputs.keys()
            self._outputs = outputs
            self.hub.outputs_changed(self.id, changed)

    def _levels(self, operation, vcc):
        read = self._level
        if operation in _GATES:
            gate = _GATES[operation]
            return {out: (gate(bits), vcc) for out, inputs in self.MODEL.channels
                    if None not in (bits := tuple(read(pin) for pin in inputs))}
        if operation == "buffer":
            return {out: (read(inputs[0]), vcc) for (out, inputs), enable in
                    zip(self.MODEL.channels, (1, 4, 10, 13)) if read(enable) == 0 and read(inputs[0]) is not None}
        if operation == "transceiver":
            direction = read(1)
            left, right = range(2, 10), range(18, 10, -1)
            inputs, outputs = (left, right) if direction else (right, left)
            return {out: (level, vcc) for pin, out in zip(inputs, outputs)
                    if read(19) == 0 and direction is not None and (level := read(pin)) is not None}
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
for model in MODELS:
    count = len(model.pins)
    size = (150, 144) if model.operation == "translator" else (count // 2 * 15 + 12, 60)
    CATALOG[model.kind] = type(model.asset, (LogicIC,), {
        "KIND": model.kind, "LABEL": model.label, "SIZE": size, "MODEL": model,
        "FAST_SIGNALS": model.operation in ("shift-in", "shift-out"),
        # The HC4050's inputs accept signals above its own supply.
        "INPUT_MAX": 15.0 if model.kind == "ic-74hc4050" else 5.5,
    })
