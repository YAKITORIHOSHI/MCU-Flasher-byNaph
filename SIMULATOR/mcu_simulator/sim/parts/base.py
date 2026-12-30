"""Part base class + catalog metadata."""

from __future__ import annotations

from sim.pinhub import MCU

# Filled in by basic/sensors/displays imports at the bottom of this file.
CATALOG: dict[str, type] = {}
TEXT_LIMIT = 200  # characters of a property that is a text
NOTE_LIMIT = 1000  # and of one with several lines
DATA_LIMIT = 4_000_000  # and of a picture or a drawing


class PropDef:
    __slots__ = ("ptype", "default", "label", "minimum", "maximum", "choices", "step", "lowest")

    def __init__(self, ptype: str, default, label: str, minimum=None, maximum=None,
                 choices: list | None = None, step=None, lowest: str = ""):
        self.ptype = ptype  # int | float | bool | choice | str | note (several lines) | folder | data (what only the map can make)
        self.default = default
        self.label = label
        self.minimum = minimum
        self.maximum = maximum
        self.choices = choices or []
        self.step = step
        self.lowest = lowest  # what the field of a number shows instead of its minimum


def choice_text(choice) -> str:
    """How one choice of a property is written: 4 for 4.0."""
    return f"{choice:g}" if isinstance(choice, float) else str(choice)


class Part:
    KIND = "part"
    LABEL = "Part"
    SIZE = (80, 60)  # default canvas footprint in px
    FAST_SIGNALS = False  # talks in microseconds, which the ESP32 emulator does not pass on
    ESP_BUS = ""  # the bus over which an ESP32 reaches it nevertheless: "I2C" or "SPI"
    on_esp_bus = False  # an ESP32 did
    READINGS = ()  # the pins that a board reads this part from
    LOAD_AMPS, SUPPLY_MIN = 0.0, 0.0  # a typical supply current, from the datasheet
    GIVES = False  # a supply, so its readings are what it delivers
    STACKS = False  # a battery: on the plus of another supply it adds to it
    INNER = {}  # nets inside it, which have no pin, and their roles. Its conductors name them like one
    LEADS = ()  # the properties that bring others along, see follow()
    LIVE = ()  # the properties that a person changes on the map or in the Inspector while the circuit runs
    HUNGRY = False  # a coil or a filament, which can take more than a pin of a board gives
    CALM = False  # a motor, a coil or its heat, which needs no look more often than once in a millisecond
    ONLY_WORDS = False  # a note for whoever reads the map, and no component of the circuit
    SHOWS_WAVE = False  # what it tells comes from Branch.mean() or flows, and not from Branch.means alone
    TOGETHER = False  # its paths only make sense together, as those of a transformer
    WATCHES = False  # acts at the moment when a voltage gets to one of its thresholds, see watches()
    BEATS = False  # and follows each pulse of a PWM output, also where no capacitor needs it

    def __init__(self, pid: str, props: dict | None = None):
        self.id = pid
        self.props: dict = {}
        self.props.update(self._defaults())
        for name in self.LEADS:  # an older project tells the color of an LED and not its voltage
            if props and name in props:
                self.props.update(self.follow(name, self.props | props))
        if props:
            for key, value in props.items():
                if key in self.props or key.startswith("_"):
                    self.props[key] = value
        # electrical state used by the hub
        self.broken = False
        self.drives: dict = {}  # pin: the level it drives, or None while it lets go
        self._analog_volts: float | None = None
        self.pulses: dict = {}  # output pin: (duty, frequency) while it passes a PWM signal on
        self.switches: dict = {}  # number of a conductor: 0 while its transistor is off. PinHub.turn() changes it
        self.hub = None
        self.emit = None  # set by the engine: fn(event, **data)

    def _defaults(self) -> dict:
        out = {}
        for name in dir(type(self)):
            pd = getattr(type(self), name, None)
            if isinstance(pd, PropDef):
                out[name] = pd.default
        return out

    def prop_defs(self) -> dict[str, PropDef]:
        out = {}
        for name in dir(type(self)):
            pd = getattr(type(self), name, None)
            if isinstance(pd, PropDef):
                out[name] = pd
        return out

    def follow(self, name: str, values: dict) -> dict:
        """The other properties that the new value of ``name`` usually comes with, as an LED's color does with a voltage."""
        return {}

    def set_prop(self, name: str, value) -> None:
        if name in self.props:
            if name in self.LEADS and value != self.props[name]:
                self.props.update(self.follow(name, self.props | {name: value}))
            self.props[name] = value
            self.on_prop(name, value)

    def set_props(self, values: dict) -> None:
        """Set several at once. A value that somebody sets goes before one that another brings along."""
        for name in sorted(values, key=lambda name: name not in self.LEADS):
            self.set_prop(name, values[name])

    def on_prop(self, name: str, value) -> None:  # noqa: B027
        pass

    @property
    def live(self) -> bool:
        """Whether the part sits in a circuit that is switched on."""
        return self.hub is not None and self.hub.live

    # ── electrical interface ─────────────────────────────────────────────────
    ONLY_JOINS = False  # it is nothing but wire, so none of its terminals drives a net or listens to one

    def terminals(self) -> dict[str, dict]:
        """{pin_name: {"kind": "digital"|"analog"|"i2c", "label": str, "hint": str}}"""
        return {}

    @property
    def beyond_esp(self) -> bool:
        """Whether an ESP32 is wired to a signal of this part that its emulator samples too slowly."""
        if not self.FAST_SIGNALS or self.on_esp_bus or self.hub is None:
            return False
        nets = (self.hub.nets.get(self.hub.term_net.get((self.id, pin))) for pin in self.terminals()
                if pin not in ("VCC", "GND"))
        return any(kind == MCU and isinstance(key, tuple) and key[0] in self.hub.logic_volts and isinstance(key[1], int)
                   for net in nets if net is not None for kind, key in net.members)

    def internal_connections(self):
        """Pairs of directly connected terminals within a passive part."""
        return ()

    def fixed_connections(self):
        """The ones that stay connected whatever a person or the circuit does with the part."""
        return self.internal_connections()

    def conductors(self):
        """What conducts between two of its terminals: (from, to, ohms, volts lost on the way, as in a diode)."""
        return ()

    def compares(self):
        """The pins whose voltages decide what it does, in groups of those that it compares with each other."""
        return ()

    def watches(self):
        """What it waits for: (pin, other pin or None, share, volts, side), ... It acts once the pin has more than that share of
        the other one's voltage and these volts, or less where the side is -1. By then it has to do something else."""
        return ()

    def load_amps(self, volts: float) -> float:
        """What it draws from ``volts`` at its supply pins, on top of what conducts through it."""
        return self.LOAD_AMPS if volts >= self.SUPPLY_MIN else 0.0

    def strain(self, engine):
        """What wears it out, beside too high a supply: (title, where, reading, warning, damage, unit), ..."""
        return ()

    def on_current(self, pins, flow, strength: float, nominal: float, cycles: int) -> None:  # noqa: B027
        """What a diode of this part carries now, as [(share of the time, volts, amps), ...], on a supply of
        ``nominal`` volts that still gives ``strength`` of its usual current."""

    def tied(self, inner) -> str | None:
        """The pin that a net inside it is at now, for a supply that adds up its load."""

    def charge(self, index) -> tuple[float, float]:
        """What its path with this number remembers, if its law is one that does: volts, amperes, or both. See `sim/transient.py`."""
        return 0.0, 0.0

    def keep(self, index, one, two, volts, amps) -> None:  # noqa: B027
        """Remember that from now on. ``volts`` and ``amps`` are what the path has now, or None if they are as in the last cycle."""

    def listens(self, pin) -> bool:
        """Whether this input follows a loose wire's every change."""
        return False

    def pin_drive(self, pin):
        return self.drives.get(pin), None

    def shows(self, pin) -> tuple:
        """What an output of it gives, for the charges on its wire: (its level, its (duty, frequency) while it pulses)."""
        return self.pin_drive(pin)[0], self.pulses.get(pin)

    def on_attached(self, engine) -> None:  # noqa: B027
        """Called by the engine after hub registration."""
        pass

    def on_net(self, pin_name: str, net, cycles: int) -> None:  # noqa: B027
        pass

    def on_clock_reset(self) -> None:  # noqa: B027
        """Called before the MCU clock returns to cycle zero."""

    def tick(self, dt: float, cycles: int) -> None:  # noqa: B027
        pass

    def spec(self) -> str:
        """The value one would buy it by, such as 220 Ω, for its name and the list of components."""
        return ""

    def for_window(self) -> dict:
        """What the window's copy of a running part gets in place of the same attributes here, see `sim/mirror.py`: less of a long memory."""
        return {}

    def state(self) -> dict:
        """GUI-facing snapshot for drawing."""
        return {}

    def destroy(self) -> None:  # noqa: B027
        pass

    def serialize(self) -> dict:
        return {"kind": self.KIND, "props": dict(self.props)}

    @staticmethod
    def load_props(cls, data: dict) -> dict:
        return {k: v for k, v in (data or {}).items()}


class PoweredPart(Part):
    """A module with distinct VCC and ground terminals."""

    SUPPLY_MIN = 3.0
    SUPPLY_MAX = 5.5
    SUPPLY_BURNS = None  # volts that break it, where its datasheet names more than it should get

    def terminals(self) -> dict[str, dict]:
        voltage = "5 V" if self.SUPPLY_MIN >= 4.5 else "3.3 V or 5 V"
        return {"VCC": {"kind": "power", "label": f"VCC ({voltage})"},
                "GND": {"kind": "power", "label": "GND"}}

    @property
    def supply_voltage(self) -> float:
        if self.broken:
            return 0.0
        voltage = self.hub.supply_voltage(self.id) if self.hub else 5.0
        # Above its rating a module keeps working until the stress model breaks it.
        return min(voltage, self.SUPPLY_MAX) if voltage >= self.SUPPLY_MIN else 0.0

    @property
    def powered(self) -> bool:
        return self.supply_voltage > 0

    def takes_else(self) -> None:
        """Its lights went on or off, so its supply has to look at its load again."""
        if self.hub is not None:
            self.hub.turned = True
