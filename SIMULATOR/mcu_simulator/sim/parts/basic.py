"""Basic electrical parts: LED, RGB LED, button, potentiometer, resistor,
buzzer, LDR."""

from __future__ import annotations

from collections import deque

from ..light import LightOutput
from .base import Part, PoweredPart, PropDef, CATALOG

FREQ = 16_000_000


class LedPart(Part):
    KIND = "led"
    LABEL = "LED"

    color = PropDef("choice", "red", "Color",
                    choices=["red", "green", "blue", "yellow", "orange", "white", "purple"])
    protected = PropDef("bool", False, "Series resistor present")

    SIZE = (56, 72)
    FULL_BRIGHTNESS_OHMS = 220.0

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.brightness = 0.0   # 0..1
        self.pwm_duty = None
        self.level = 0
        self._anode_path = []
        self._cathode_path = []
        self._series_ohms = 0.0
        self._light = LightOutput()
        self._supply = LightOutput(seconds=.080)  # the share of its usual current the board still delivers
        self._display_brightness = 0.0

    def terminals(self):
        return {
            "A": {"kind": "digital", "label": "A (anode)"},
            "K": {"kind": "digital", "label": "K (cathode)"},
        }

    def on_rewire(self) -> None:
        self._anode_path = self.hub.resistor_path((self.id, "A"))
        self._cathode_path = self.hub.resistor_path((self.id, "K"))
        for pin, path in (("A", self._anode_path), ("K", self._cathode_path)):
            for net, _ in path[1:]:
                net.subs.append((self.id, pin))
        self._light.clear()
        self._supply.clear()
        self._refresh_brightness(self.hub._now())

    @staticmethod
    def _signal(net):
        if net.shorted or net.passive:  # the resistor path finds what drives a net behind resistors
            return None
        if net.pwm is not None:
            return net.pwm[0], True, net.strength
        return (float(net.level), False, net.strength) if net.level is not None else None

    @staticmethod
    def source(path):
        """The one signal that reaches a lead, as (duty, is PWM, strength), and the resistance in its way."""
        if not path or path[0][0].shorted:
            return None, 0.0
        if (direct := LedPart._signal(path[0][0])) is not None:
            return direct, 0.0
        sources = {}
        for net, resistors in path[1:]:
            if (signal := LedPart._signal(net)) is not None:
                resistance = sum(part.resistance for part in resistors)
                sources[signal] = min(sources.get(signal, resistance), resistance)
        return sources.popitem() if len(sources) == 1 else (None, 0.0)

    @classmethod
    def light(cls, anode, cathode, ohms) -> float:
        """How bright a pair of signals makes an LED, from 0 to 1."""
        if anode is None or cathode is None:
            return 0.0
        return max(0.0, anode[0] - cathode[0]) * cls.FULL_BRIGHTNESS_OHMS / max(cls.FULL_BRIGHTNESS_OHMS, ohms)

    def on_net(self, pin_name, net, cycles):
        self._refresh_brightness(cycles)

    def _refresh_brightness(self, cycles: int) -> None:
        anode, ohms_a = self.source(self._anode_path)
        cathode, ohms_k = self.source(self._cathode_path)
        self._series_ohms = ohms_a + ohms_k
        lit = self.light(anode, cathode, 0.0)
        pwm = bool((anode and anode[1]) or (cathode and cathode[1]))
        self.level = int(lit > 0 and not pwm)
        self.pwm_duty = lit if pwm else None
        light = 0.0 if self.broken else self.light(anode, cathode, self._series_ohms)
        strength = anode[2] if anode is not None else 1.0
        self.brightness = light * strength
        self._light.record(cycles, light)
        self._supply.record(cycles, strength)

    def sample_light(self, cycles: int) -> None:
        self._display_brightness = (0.0 if self.broken else
                                    self._light.brightness_at(cycles) * self._supply.lowest_at(cycles, 1.0))

    def on_clock_reset(self) -> None:
        self._display_brightness = 0.0
        self._light.clear()
        self._supply.clear()
        self._refresh_brightness(0)

    def on_prop(self, name, value):
        if name == "protected" and self.hub is not None:
            self.hub.load_changed()

    def state(self):
        return {"brightness": self.brightness, "display_brightness": self._display_brightness,
                "pwm_duty": self.pwm_duty, "broken": self.broken,
                "color": self.props.get("color", "red")}


class RgbLedPart(Part):
    """Three LEDs that share one lead. Each lights by the same rules as a single LED."""
    KIND = "rgbled"
    LABEL = "RGB LED"
    common = PropDef("choice", "cathode", "Common", choices=["cathode", "anode"])
    protected = PropDef("bool", False, "Series resistors present")
    SIZE = (64, 88)

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.channels = {"R": 0.0, "G": 0.0, "B": 0.0}
        self._paths = {}

    def terminals(self):
        return {
            "R": {"kind": "digital", "label": "R"},
            "G": {"kind": "digital", "label": "G"},
            "B": {"kind": "digital", "label": "B"},
            "COM": {"kind": "digital", "label": "Common"},
        }

    def on_rewire(self) -> None:
        self._paths = {pin: self.hub.resistor_path((self.id, pin)) for pin in self.terminals()}
        for pin, path in self._paths.items():
            for net, _ in path[1:]:
                net.subs.append((self.id, pin))
        self._refresh()

    def on_net(self, pin_name, net, cycles):
        self._refresh()

    def _refresh(self) -> None:
        if not self._paths:
            return
        common, common_ohms = LedPart.source(self._paths["COM"])
        for channel in self.channels:
            lead, ohms = LedPart.source(self._paths[channel])
            anode, cathode = (common, lead) if self.props["common"] == "anode" else (lead, common)
            self.channels[channel] = LedPart.light(anode, cathode, ohms + common_ohms) * (anode[2] if anode else 1.0)

    def on_prop(self, name, value):
        if name in ("common", "protected") and self.hub is not None:
            self._refresh()
            self.hub.load_changed()

    def state(self):
        return {"channels": dict.fromkeys(self.channels, 0.0) if self.broken else dict(self.channels),
                "common": self.props.get("common", "cathode")}


class ButtonPart(Part):
    """A pushbutton that joins its two contacts while it is held. With only the first one wired it closes that
    one to ground, so a single wire is enough."""
    KIND = "button"
    LABEL = "Pushbutton"
    SIZE = (56, 56)
    pressed = PropDef("bool", False, "Pressed")
    RATED_AMPS = .05

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.is_down = bool(self.props.get("pressed", False))
        self._engine = None

    def terminals(self):
        return {"P": {"kind": "digital", "label": "Pin"},
                "C": {"kind": "digital", "label": "Other contact (ground while unwired)"}}

    @property
    def grounded(self) -> bool:
        return self.hub is None or (self.id, "C") not in self.hub.wired

    def internal_connections(self):
        return (("P", "C"),) if self.is_down and not self.grounded else ()

    def on_prop(self, name, value):
        if name == "pressed":
            self.set_pressed(bool(value))

    def set_pressed(self, down: bool) -> None:
        if self.is_down == down:
            return
        self.is_down = down
        if self._engine is not None and not self.grounded:
            self._engine.contact_changed()
        else:
            self.on_rewire()
        if self.emit:
            self.emit("part_state", part_id=self.id)

    def on_attached(self, engine) -> None:
        self._engine = engine
        self.on_rewire()

    def on_rewire(self) -> None:
        if self.hub is not None:
            self.hub.set_part_drive(self.id, "P", 0 if self.is_down and self.grounded else None)

    def state(self):
        return {"pressed": self.is_down}


class _AnalogSupplyPart(PoweredPart):
    def _apply(self) -> None:
        voltage = self.supply_voltage
        output = self.fraction() * voltage if voltage else None
        if self.hub is None:
            self._analog_volts = output
        else:
            self.hub.set_part_analog(self.id, self.OUTPUT, output)

    def on_rewire(self) -> None:
        self._apply()

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            self._apply()


class PotPart(_AnalogSupplyPart):
    KIND = "pot"
    LABEL = "Potentiometer"
    percent = PropDef("float", 50.0, "Position", minimum=0.0, maximum=100.0, step=1.0)
    SIZE = (72, 80)
    OUTPUT = "W"

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._apply()

    def terminals(self):
        return {"W": {"kind": "analog", "label": "Wiper"}, **super().terminals()}

    def on_prop(self, name, value):
        if name == "percent":
            self._apply()

    def fraction(self) -> float:
        return float(self.props.get("percent", 50.0)) / 100.0

    def set_percent(self, pct: float) -> None:
        pct = max(0.0, min(100.0, pct))
        self.props["percent"] = pct
        self._apply()
        if self.emit:
            self.emit("part_state", part_id=self.id)

    def state(self):
        return {"percent": float(self.props.get("percent", 50.0)),
                "volts": self._analog_volts or 0.0}


class ResistorPart(Part):
    KIND = "resistor"
    LABEL = "Resistor"
    ohms = PropDef("float", 220.0, "Resistance (Ω)", minimum=0.10, maximum=100_000_000.0)
    SIZE = (40, 20)
    RATED_WATTS = .25
    _LEGACY_OHMS = {"1k": 1000, "2k2": 2200, "4k7": 4700, "10k": 10000}

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.props["ohms"] = self._parse_ohms(self.props["ohms"]) or self.ohms.default

    @classmethod
    def _parse_ohms(cls, value) -> float | None:
        if isinstance(value, str):
            value = cls._LEGACY_OHMS.get(value, value)
        if isinstance(value, bool):
            return None
        try:
            value = float(value)
        except (ValueError, TypeError, OverflowError):
            return None
        if cls.ohms.minimum <= value <= cls.ohms.maximum:
            return round(value, 2)
        return None

    @property
    def resistance(self) -> float:
        return self.props["ohms"]

    def resistance_label(self) -> str:
        value = self.resistance
        if value >= 1_000_000:
            return f"{value / 1_000_000:.8f}".rstrip("0").rstrip(".") + "MΩ"
        if value >= 1000:
            return f"{value / 1000:.5f}".rstrip("0").rstrip(".") + "kΩ"
        return f"{value:.2f}".rstrip("0").rstrip(".") + " Ω"

    def set_prop(self, name: str, value) -> None:
        if name == "ohms":
            value = self._parse_ohms(value)
            if value is None or value == self.resistance:
                return
        super().set_prop(name, value)

    def on_prop(self, name: str, value) -> None:
        if name == "ohms" and self.hub is not None:
            self.hub.resistance_changed(self.id)

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1"},
                "2": {"kind": "digital", "label": "2"}}

    def state(self):
        return {"ohms": self.resistance}


class BreadboardPart(Part):
    KIND = "breadboard"
    LABEL = "Breadboard"
    SIZE = (204, 190)
    COLUMNS = range(1, 16)
    RAILS = ("T+", "T-", "B+", "B-")
    RAIL_SECTIONS = (range(1, 16),)

    def terminals(self):
        holes = [f"{row}{column}" for row in "ABCDEFGHIJ" for column in self.COLUMNS]
        holes.extend(f"{rail}{hole}" for rail in self.RAILS
                     for section in self.RAIL_SECTIONS for hole in section)
        return {name: {"label": name} for name in holes}

    def internal_connections(self):
        for rail in self.RAILS:
            for section in self.RAIL_SECTIONS:
                yield from ((f"{rail}{a}", f"{rail}{b}") for a, b in zip(section, section[1:]))
        for column in self.COLUMNS:
            for strip in ("ABCDE", "FGHIJ"):
                yield from ((f"{a}{column}", f"{b}{column}") for a, b in zip(strip, strip[1:]))

    def wiring_hint(self) -> str:
        if not self.RAILS:
            return "Five-hole strips"
        if len(self.RAIL_SECTIONS) > 1:
            return "Five-hole strips and four power rails split in the middle"
        return "Five-hole strips and four continuous power rails"

    def connected_holes(self, name: str):
        row = name.rstrip("0123456789")
        number = name[len(row):]
        if row in self.RAILS:
            hole = int(number)
            section = next(group for group in self.RAIL_SECTIONS if hole in group)
            return (f"{row}{column}" for column in section)
        strip = "ABCDE" if row in "ABCDE" else "FGHIJ"
        return (f"{other}{number}" for other in strip)


class TinyBreadboardPart(BreadboardPart):
    KIND = "breadboard-tiny"
    LABEL = "Tiny breadboard"
    SIZE = (185, 138)
    COLUMNS = range(1, 18)
    RAILS = ()
    RAIL_SECTIONS = ()


class SmallBreadboardPart(BreadboardPart):
    KIND = "breadboard-small"
    LABEL = "Small breadboard"
    SIZE = (323, 215)
    COLUMNS = range(1, 31)
    RAIL_SECTIONS = (range(1, 26),)


class FullBreadboardPart(BreadboardPart):
    KIND = "breadboard-full-connected"
    LABEL = "Full breadboard"
    SIZE = (650, 215)
    COLUMNS = range(1, 64)
    RAIL_SECTIONS = (range(1, 51),)


class SplitBreadboardPart(FullBreadboardPart):
    KIND = "breadboard-full-split"
    LABEL = "Split breadboard"
    RAIL_SECTIONS = (range(1, 26), range(26, 51))


BREADBOARD_VARIANTS = (TinyBreadboardPart, SmallBreadboardPart, FullBreadboardPart, SplitBreadboardPart)


class BuzzerPart(Part):
    KIND = "buzzer"
    LABEL = "Piezo buzzer"
    kind = PropDef("choice", "passive", "Type", choices=["passive", "active"])
    SIZE = (64, 64)
    RATED_VOLTS = {"passive": (25.0, 30.0), "active": (5.5, 8.0)}  # warning, damage

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.on_clock_reset()

    def on_clock_reset(self) -> None:
        self._level = 0
        self._pwm = None      # (duty, frequency) while a timer drives the pin
        self._rises = deque(maxlen=9)  # when the last pulses began

    def terminals(self):
        return {"S": {"kind": "digital", "label": "Signal (+)"},
                "GND": {"kind": "power", "label": "GND (−)"}}

    def on_net(self, pin_name, net, cycles):
        ground = self.hub.nets[self.hub.term_net[(self.id, "GND")]]
        signal = self.hub.nets[self.hub.term_net[(self.id, "S")]]
        if len(ground.members) > 1 and (ground.level != 0 or ground.pwm is not None):
            self.on_clock_reset()
            return
        self._pwm = signal.pwm if signal.pwm and signal.pwm[1] else None
        level = int(bool(signal.level)) if self._pwm is None else 0
        if level and not self._level:
            self._rises.append(cycles)
        self._level = level

    @property
    def frequency(self) -> float:
        """What it sounds now. An active buzzer has its own 2300 Hz tone, a passive one needs a changing signal."""
        if self.broken:
            return 0.0
        if self.props["kind"] == "active":
            return 2300.0 if self._level or self._pwm and self._pwm[0] > 0 or self._pulsed() else 0.0
        if self._pwm is not None:
            return self._pwm[1] if 0 < self._pwm[0] < 1 else 0.0
        return self._pulsed()

    def _pulsed(self) -> float:
        """The frequency of the pulses, or 0 once they have stopped."""
        if len(self._rises) < 2 or self.hub is None:
            return 0.0
        period = (self._rises[-1] - self._rises[0]) / (len(self._rises) - 1)
        if period <= 0 or self.hub._now() - self._rises[-1] > max(2.5 * period, FREQ / 50):
            return 0.0
        return FREQ / period if 10 <= FREQ / period <= 20000 else 0.0

    @property
    def active(self) -> bool:
        return self.frequency > 0

    def state(self):
        return {"frequency": self.frequency, "active": self.active, "kind": self.props.get("kind", "passive")}


class LdrPart(_AnalogSupplyPart):
    KIND = "ldr"
    LABEL = "Photoresistor"
    lux = PropDef("float", 50.0, "Light level", minimum=0.0, maximum=100.0, step=1.0)
    SIZE = (110, 58)
    OUTPUT = "S"

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._apply()

    def terminals(self):
        return {"S": {"kind": "analog", "label": "Sense"}, **super().terminals()}

    def on_prop(self, name, value):
        if name == "lux":
            self._apply()

    def fraction(self) -> float:
        lux = float(self.props.get("lux", 50.0))
        # Bright → low resistance → higher voltage on the divider sense node.
        return 0.08 + 0.92 * (lux / 100.0) ** 1.4

    def set_lux(self, lux: float) -> None:
        self.props["lux"] = max(0.0, min(100.0, lux))
        self._apply()
        if self.emit:
            self.emit("part_state", part_id=self.id)

    def state(self):
        return {"lux": float(self.props.get("lux", 50.0)), "volts": self._analog_volts or 0.0}


CATALOG.update({
    LedPart.KIND: LedPart,
    RgbLedPart.KIND: RgbLedPart,
    ButtonPart.KIND: ButtonPart,
    PotPart.KIND: PotPart,
    ResistorPart.KIND: ResistorPart,
    BreadboardPart.KIND: BreadboardPart,
    BuzzerPart.KIND: BuzzerPart,
    LdrPart.KIND: LdrPart,
})
CATALOG.update((board.KIND, board) for board in BREADBOARD_VARIANTS)
