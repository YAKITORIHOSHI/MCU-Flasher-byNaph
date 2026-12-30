"""Basic electrical parts: LED, RGB LED, button, potentiometer, resistor,
buzzer, LDR."""

from __future__ import annotations

from collections import deque
from math import inf
from typing import NamedTuple

from ..circuit import LED_DROP
from ..light import LightOutput
from ..solver import laws
from .base import Part, PoweredPart, PropDef, CATALOG

FREQ = 16_000_000


FULL_BRIGHTNESS_OHMS = 220.0


def brightness(flow, supply, inside=0.0) -> float:
    """How bright a current makes an LED, from 0 to 1. Full brightness is what ``supply`` volts deliver through 220 Ω.
    Up to that many ohms can be ``inside`` it."""
    total = 0.0
    for share, volts, amps in flow:
        if amps > 1e-9 and supply > 0:
            ohms = round((supply - volts) / amps + inside, 1)
            total += share * (min(1.0, FULL_BRIGHTNESS_OHMS / ohms) if ohms > 0 else 1.0)
    return total


class Glow:
    """One light of an LED. The eye averages what blinks too fast, and sees a dip of the supply."""

    def __init__(self):
        self.now = 0.0  # 0..1
        self.seen = 0.0  # what the canvas shows
        self._light = LightOutput()
        self._supply = LightOutput(seconds=.080)  # the share of its usual current the board still delivers

    def __reduce__(self):  # on its way to the window it takes along what is seen, and not how that came about
        return _lit, (self.now, self.seen)

    def clear(self):
        self._light.clear()
        self._supply.clear()

    @property
    def past(self) -> tuple:
        """What the eye still remembers of it."""
        return self._light.steps, self._supply.steps

    @past.setter
    def past(self, past) -> None:
        self._light.steps, self._supply.steps = past

    def record(self, cycles, light, strength):
        self.now = light * strength
        self._light.record(cycles, light)
        self._supply.record(cycles, strength)

    def sample(self, cycles):
        self.seen = self._light.brightness_at(cycles) * self._supply.lowest_at(cycles, 1.0)


def _lit(now, seen) -> Glow:
    glow = Glow()
    glow.now, glow.seen = now, seen
    return glow


class _LightPart(Part):
    """Shared by everything made of LEDs. Their pins carry the current that the circuit works out."""

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.glow = {pin: Glow() for pin in self.LIGHTS}

    @property
    def inside(self) -> float:
        """The resistor that it brings along."""
        return FULL_BRIGHTNESS_OHMS if self.props["protected"] else 0.0

    def on_current(self, pins, flow, strength, nominal, cycles):
        volts = LED_DROP + strength * (nominal - LED_DROP)  # what a sagging supply still gives, see PinHub.recompute
        self.glow[next(pin for pin in pins if pin in self.glow)].record(
            cycles, 0.0 if self.broken else brightness(flow, volts, self.inside), strength)

    def on_rewire(self) -> None:
        for glow in self.glow.values():
            glow.clear()
            glow.record(self.hub._now(), 0.0, 1.0)

    def on_clock_reset(self) -> None:
        for glow in self.glow.values():
            glow.clear()
            glow.seen = 0.0
            glow.record(0, 0.0 if self.broken else glow.now, 1.0)

    def sample_light(self, cycles: int) -> None:
        for glow in self.glow.values():
            glow.sample(cycles)
            if self.broken:
                glow.seen = 0.0

    def on_prop(self, name, value):
        if name in ("common", "protected") and self.hub is not None:
            self.hub.conductors_changed()


class LedColor(NamedTuple):
    """What LEDs of one color have in common, as the owner's table of 2026-12-26 lists it for 3 and 5 mm at 20 mA."""
    nanometers: tuple[int, int] | None  # None for a mixed light such as white
    volts: tuple[float, float]
    ohms: int  # the resistor that lets about 10 mA through at 5 V
    typical: tuple[int, float]  # wavelength and forward voltage of the usual one


LED_TYPES = {
    "infrared": LedColor((850, 940), (1.2, 1.7), 390, (940, 1.4)),
    "red": LedColor((620, 660), (1.8, 2.2), 330, (625, 2.0)),
    "orange": LedColor((590, 620), (2.0, 2.2), 330, (605, 2.1)),
    "yellow": LedColor((585, 595), (2.0, 2.4), 330, (590, 2.1)),
    "yellow-green": LedColor((565, 575), (2.0, 2.4), 330, (570, 2.1)),
    "green": LedColor((515, 535), (2.8, 3.4), 220, (525, 3.0)),
    "blue": LedColor((450, 475), (2.8, 3.4), 220, (465, 3.0)),
    "uv-a": LedColor((365, 405), (3.0, 4.0), 180, (395, 3.4)),
    "white": LedColor(None, (2.8, 3.4), 220, (0, 3.0)),
    "pink": LedColor(None, (2.8, 3.4), 220, (0, 3.0)),
    "purple": LedColor(None, (2.8, 3.4), 220, (0, 3.0)),
}
LED_TEST_AMPS = .0136  # where the forward voltage counts: 5 V and 220 Ω give a red one (5 V - 2 V) / 220 Ω


def led_law(volts, nanometers=0, inside=0.0):
    """The curve of an LED with this forward voltage. The ones of gallium nitride, from violet to green and white, bend more
    softly than red ones, and infrared ones harder."""
    ideality, ohms = (1.7, 2.0) if nanometers > 750 else (1.9, 5.0) if nanometers > 560 else (3.0, 15.0)
    return laws.diode(volts - LED_TEST_AMPS * ohms, LED_TEST_AMPS, ideality * laws.THERMAL_VOLTS, ohms + inside)


class ColoredLight(_LightPart):
    """Light of one color. Choosing the color brings the values that it usually has, and each can be changed after that."""
    color = PropDef("choice", "red", "Color", choices=list(LED_TYPES))
    wavelength = PropDef("int", 625, "Wavelength (nm)", minimum=0, maximum=1000, step=1, lowest="Mixed")
    forward_volts = PropDef("float", 2.0, "Forward voltage (V)", minimum=1.0, maximum=4.5, step=.1)
    most_ma = PropDef("int", 20, "Highest current (mA)", minimum=1, maximum=100, step=1)
    LEADS = "color",

    def follow(self, name, values):
        kind = LED_TYPES.get(values[name])
        return dict(zip(("wavelength", "forward_volts"), kind.typical)) if kind else {}

    @property
    def law(self):
        return led_law(float(self.props["forward_volts"]), self.props["wavelength"], self.inside)

    def on_prop(self, name, value):
        if name in ("color", "forward_volts", "wavelength") and self.hub is not None:
            self.hub.conductors_changed()
        super().on_prop(name, value)

    def data(self) -> str:
        """What its datasheet would say, in one line."""
        length = self.props["wavelength"]
        return f"{f'{length} nm' if length else 'mixed light'}, {self.props['forward_volts']:g} V, up to {self.props['most_ma']} mA"

    @property
    def advice(self) -> str:
        """The resistor for about 10 mA at 5 V."""
        ohms = LED_TYPES[self.props["color"]].ohms
        return f"{ohms} Ω at 5 V gives about {max(0.0, 5 - self.props['forward_volts']) / ohms * 1000:.0f} mA"


class LedPart(ColoredLight):
    KIND = "led"
    LABEL = "LED"

    size = PropDef("choice", "5 mm", "Size", choices=["3 mm", "5 mm"])
    protected = PropDef("bool", False, "Series resistor present")

    SIZE = (56, 87)
    LIGHTS = ("A",)

    def terminals(self):
        return {
            "A": {"kind": "digital", "label": "A (anode)"},
            "K": {"kind": "digital", "label": "K (cathode)"},
        }

    def conductors(self):
        return (("A", "K", 1.0, self.law),)

    def spec(self):
        return f"{self.props['color']}, {self.props['size']}"

    @property
    def brightness(self) -> float:
        return self.glow["A"].now

    def state(self):
        return {"brightness": self.brightness, "display_brightness": self.glow["A"].seen, "broken": self.broken,
                "color": self.props["color"], "size": self.props["size"]}


class RgbLedPart(_LightPart):
    """Three LEDs that share one lead. Each lights by the same rules as a single LED."""
    KIND = "rgbled"
    LABEL = "RGB LED"
    common = PropDef("choice", "cathode", "Common", choices=["cathode", "anode"])
    protected = PropDef("bool", False, "Series resistors present")
    SIZE = (60, 80)
    LIGHTS = ("R", "G", "B")
    TYPES = "red", "green", "blue"

    def terminals(self):
        return {
            "R": {"kind": "digital", "label": "R"},
            "G": {"kind": "digital", "label": "G"},
            "B": {"kind": "digital", "label": "B"},
            "COM": {"kind": "digital", "label": "Common"},
        }

    def conductors(self):
        anode = self.props["common"] == "anode"
        return tuple((("COM", pin) if anode else (pin, "COM")) + (1.0, led_law(volts, nanometers, self.inside))
                     for pin, (nanometers, volts) in zip(self.LIGHTS, (LED_TYPES[color].typical for color in self.TYPES)))

    def spec(self):
        return f"common {self.props['common']}"

    def state(self):
        return {"channels": {pin: glow.now for pin, glow in self.glow.items()},
                "display_channels": {pin: glow.seen for pin, glow in self.glow.items()},
                "common": self.props.get("common", "cathode")}


class ButtonPart(Part):
    """A pushbutton with four legs. The two on each side always connect, and pressing it joins both sides.
    With only the first side wired it closes that one to ground, so a single wire is enough."""
    KIND = "button"
    LABEL = "Pushbutton"
    SIZE = (60, 56)
    READINGS = "P", "C"
    pressed = PropDef("bool", False, "Pressed")
    RATED_AMPS = .05

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.is_down = bool(self.props.get("pressed", False))
        self.held = False  # it stays down without a finger on it
        self._engine = None

    def terminals(self):
        return {"P": {"kind": "digital", "label": "1 (left)"},
                "P2": {"kind": "digital", "label": "1 (right)"},
                "C": {"kind": "digital", "label": "2 (right)"},
                "C2": {"kind": "digital", "label": "2 (left)"}}

    @property
    def grounded(self) -> bool:
        return self.hub is None or self.hub.wired.isdisjoint(((self.id, "C"), (self.id, "C2")))

    def fixed_connections(self):
        return ("P", "P2"), ("C", "C2")

    def internal_connections(self):
        return *self.fixed_connections(), *((("P", "C"),) if self.is_down and not self.grounded else ())

    def press(self, down: bool, _key: str = "") -> None:
        """A finger pushes it or lets go. Pushing one that is held takes it over, so letting go releases it."""
        if down:
            self.held = False
        if not self.held:
            self.set_pressed(down)

    def hold(self, held: bool, _key: str = "") -> None:
        """Keep it down, or let it come up again."""
        self.held = held
        self.set_pressed(held)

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
        return {"pressed": self.is_down, "held": self.held}


class SlideSwitchPart(Part):
    """Its middle pin connects to the one on the side where the slider is."""
    KIND, LABEL = "slide-switch", "Slide switch"
    SIZE = (80, 45)
    RATED_AMPS = .5
    LIVE = "position",
    position = PropDef("choice", "left", "Slider", choices=["left", "right"])

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._engine = None

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1 (left)"}, "C": {"kind": "digital", "label": "Common"},
                "2": {"kind": "digital", "label": "2 (right)"}}

    def internal_connections(self):
        return (("C", "1" if self.props["position"] == "left" else "2"),)

    def fixed_connections(self):
        return ()

    def on_attached(self, engine) -> None:
        self._engine = engine

    def on_prop(self, name, value):
        if self._engine is not None:
            self._engine.contact_changed()

    def state(self):
        return {"position": self.props["position"]}


class HeaderPart(Part):
    """A row of sockets that stands in a breadboard and takes wires on top."""
    KIND, LABEL = "header-8", "8-pin header"
    SIZE = (125, 20)
    ONLY_JOINS = True

    def terminals(self):
        return {str(pin): {"label": str(pin)} for pin in range(1, 9)}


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
    SIZE = (115, 115)
    OUTPUT = "W"
    LIVE = "percent",
    READINGS = OUTPUT,
    OHMS = 10_000.0

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._apply()

    @property
    def _on_track(self) -> bool:
        """Its track conducts like a real one once an end is wired. Older projects may wire only the wiper."""
        return self.hub is not None and not self.hub.wired.isdisjoint(((self.id, "VCC"), (self.id, "GND")))

    def conductors(self):
        if not self._on_track:
            return ()
        return (("VCC", "W", max(.01, self.OHMS * (1 - self.fraction())), 0.0),
                ("W", "GND", max(.01, self.OHMS * self.fraction()), 0.0))

    def _apply(self) -> None:
        if self._on_track:
            self.hub.resistance_changed(self.id)
        else:
            super()._apply()

    def on_rewire(self) -> None:
        if self._on_track:
            self._analog_volts = None
        else:
            super().on_rewire()

    def on_net(self, pin_name, net, cycles):
        if not self._on_track:
            super().on_net(pin_name, net, cycles)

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
        volts = self.hub.volts((self.id, "W")) if self._on_track else self._analog_volts or 0.0
        return {"percent": float(self.props.get("percent", 50.0)), "volts": volts}


class ResistorPart(Part):
    KIND = "resistor"
    LABEL = "Resistor"
    ohms = PropDef("float", 220.0, "Resistance (Ω)", minimum=0.10, maximum=100_000_000.0)
    watts = PropDef("choice", .25, "Power rating (W)",
                    choices=[.125, .25, .5, 1.0, 2.0, 3.0, 4.0, 5.0, 7.0, 10.0, 15.0, 20.0, 25.0, 50.0])
    SIZE = (60, 20)
    _LEGACY_OHMS = {"1k": 1000, "2k2": 2200, "4k7": 4700, "10k": 10000}

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.props["ohms"] = self._parse_ohms(self.props["ohms"]) or self.ohms.default
        if self.props["watts"] not in self.watts.choices:
            self.props["watts"] = self.watts.default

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
        if not value > 0 or value == inf:
            return None
        return round(min(cls.ohms.maximum, max(cls.ohms.minimum, value)), 2)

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

    def conductors(self):
        return (("1", "2", self.resistance, 0.0),)

    def spec(self):
        return f"{self.resistance_label()}, {self.props['watts']:g} W"

    def state(self):
        return {"ohms": self.resistance, "watts": self.props["watts"]}


class _VariableResistor(Part):
    """Two legs, and a resistance that follows what it measures."""
    SIZE = (45, 90)
    WATTS = .1

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1"}, "2": {"kind": "digital", "label": "2"}}

    def conductors(self):
        return (("1", "2", self.resistance, 0.0),)

    def on_prop(self, name, value):
        if self.hub is not None and name in self.LIVE:
            self.hub.resistance_changed(self.id)

    def state(self):
        return {**{name: self.props[name] for name in self.LIVE}, "ohms": self.resistance}


class PhotoresistorPart(_VariableResistor):
    KIND, LABEL = "photoresistor", "Photoresistor GL5528"
    SIZE = (45, 75)
    LIVE = "lux", "show_control"
    lux = PropDef("float", 50.0, "Light level", minimum=0.0, maximum=100.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")

    @property
    def resistance(self) -> float:
        """1 MΩ in the dark, 14 kΩ in a room and 200 Ω in the sun."""
        return 10 ** (6 - 3.7 * self.props["lux"] / 100)


class FlexSensorPart(_VariableResistor):
    KIND, LABEL = "flex", "Flex sensor"
    SIZE = (45, 330)
    LIVE = "bend", "show_control"
    bend = PropDef("float", 0.0, "Bend (°)", minimum=0.0, maximum=90.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")

    @property
    def resistance(self) -> float:
        return 25_000 + 75_000 * self.props["bend"] / 90


class ForceSensorPart(_VariableResistor):
    KIND, LABEL = "force", "Force sensor FSR402"
    SIZE = (105, 300)
    LIVE = "force", "show_control"
    force = PropDef("float", 0.0, "Force (N)", minimum=0.0, maximum=20.0, step=.1)
    show_control = PropDef("bool", False, "Show control")

    @property
    def resistance(self) -> float:
        """It feels nothing below 0.2 N. From there on its resistance falls about as the force grows."""
        force = self.props["force"]
        return 10e6 if force < .2 else 10_000 / force ** .9


RESISTIVE_SENSORS = PhotoresistorPart, FlexSensorPart, ForceSensorPart


class BreadboardPart(Part):
    KIND = "breadboard"
    LABEL = "Breadboard"
    SIZE = (306, 300)
    ONLY_JOINS = True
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
    SIZE = (277.5, 207)
    COLUMNS = range(1, 18)
    RAILS = ()
    RAIL_SECTIONS = ()


class SmallBreadboardPart(BreadboardPart):
    KIND = "breadboard-small"
    LABEL = "Small breadboard"
    SIZE = (484.5, 322.5)
    COLUMNS = range(1, 31)
    RAIL_SECTIONS = (range(1, 26),)


class FullBreadboardPart(BreadboardPart):
    KIND = "breadboard-full-connected"
    LABEL = "Full breadboard"
    SIZE = (975, 322.5)
    COLUMNS = range(1, 64)
    RAIL_SECTIONS = (range(1, 51),)


class SplitBreadboardPart(FullBreadboardPart):
    KIND = "breadboard-full-split"
    LABEL = "Split breadboard"
    RAIL_SECTIONS = (range(1, 26), range(26, 51))


BREADBOARD_VARIANTS = (TinyBreadboardPart, SmallBreadboardPart, FullBreadboardPart, SplitBreadboardPart)


class BuzzerPart(Part):
    KIND = "buzzer"
    LABEL = "Passive buzzer"
    TONE = 0  # Hz that it makes by itself. A passive one only follows its signal
    SIZE = (100, 118)
    RATED_VOLTS = (25.0, 30.0)  # warning, damage
    OHMS = 100_000.0  # a piezo lets hardly any direct current through
    SOUND_AMPS = .004  # that it takes on top of that while it sounds
    SHOWS_WAVE = True
    STARTS = 2.0  # volts from its signal to its ground that count as on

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

    def _grounded(self) -> bool:
        """Whether its GND has a wire. Without one it counts as grounded, so that a single wire is enough."""
        return self.hub is not None and (self.id, "GND") in self.hub.wired

    def conductors(self):
        return (("S", "GND", self.OHMS, 0.0),) if self._grounded() else ()

    def on_net(self, pin_name, net, cycles):
        ground, signal = (self.hub.nets[self.hub.term_net[self.id, pin]] for pin in ("GND", "S"))
        if not self._grounded() or ground.source == 0.0:
            self._pwm = signal.pwm if signal.pwm and signal.pwm[1] else None
            level = int(bool(signal.level)) if self._pwm is None else 0
        else:  # a transistor switches its other leg
            self._pwm = None
            level = int(self.hub.volts((self.id, "S")) - self.hub.volts((self.id, "GND")) > self.STARTS)
        if level and not self._level:
            self._rises.append(cycles)
        self._level = level

    @property
    def frequency(self) -> float:
        """What it sounds now. An active buzzer has its own tone, a passive one needs a changing signal."""
        if self.broken:
            return 0.0
        low, high = self._swing()
        if self.TONE:
            return self.TONE if high > self.STARTS or self.pulsed or not self._grounded() and (self._level or self._pwm and self._pwm[0] > 0) else 0.0
        if self._pwm is not None:
            return self._pwm[1] if 0 < self._pwm[0] < 1 else 0.0
        if high - low > self.STARTS / 2:
            return self.hub.beat((self.id, "S"), (self.id, "GND"))
        return self.pulsed

    def _swing(self) -> tuple[float, float]:
        """The lowest and the highest volts across it in what repeats itself now."""
        seen = [volts for branch in self.hub.part_branches.get(self.id, ()) for flow in branch.flows for share, volts, _ in flow if share > 0] if self.live else []
        return (min(seen), max(seen)) if seen else (0.0, 0.0)

    @property
    def pulsed(self) -> float:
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
        return {"frequency": self.frequency, "active": self.active}


class ActiveBuzzerPart(BuzzerPart):
    KIND = "buzzer-active"
    LABEL = "Active buzzer"
    TONE = 2300.0
    RATED_VOLTS = (5.5, 8.0)
    OHMS, SOUND_AMPS = 200.0, 0.0  # 25 mA at 5 V


BUZZERS = (BuzzerPart, ActiveBuzzerPart)


class LdrPart(_AnalogSupplyPart):
    KIND = "ldr"
    LABEL = "Photoresistor module"
    LIVE = "lux", "show_control"
    lux = PropDef("float", 50.0, "Light level", minimum=0.0, maximum=100.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")
    SIZE = (265, 94)
    OUTPUT = "S"
    READINGS = OUTPUT,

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

    def load_amps(self, volts):
        return volts * self.fraction() / 10_000  # through the sensor and the 10 kΩ resistor of its module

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
    LdrPart.KIND: LdrPart,
})
CATALOG.update((part.KIND, part) for part in (*BREADBOARD_VARIANTS, *BUZZERS, *RESISTIVE_SENSORS, SlideSwitchPart, HeaderPart))
