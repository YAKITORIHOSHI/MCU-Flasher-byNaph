"""The function generator and the oscilloscope. The multimeter is in `meter.py`."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from math import sin, tau

from ..pinhub import AC_PHASES
from .base import CATALOG, Part, PropDef
from .integrated import MOST_STEPS, ACSupply
from .meter import amount

CLOCK_HZ = 16_000_000
ORDERED = 51_200  # steps in a second that can be put on the circuit at their own time
AHEAD = 6000  # cycles that are planned in one tick, which is more than the engine's longest one


class FunctionGeneratorPart(ACSupply):
    """A bench generator: a wave of 0 to 10 V from peak to peak, moved up or down by its offset."""
    KIND, LABEL = "function-generator", "Function generator"
    SIZE = (330, 210)
    LIVE = "frequency", "amplitude", "offset", "waveform", "enabled"
    frequency = PropDef("float", 1000.0, "Frequency (Hz)", minimum=1, maximum=1_000_000, step=1)
    amplitude = PropDef("float", 5.0, "Amplitude (V peak to peak)", minimum=0, maximum=10, step=.1)
    offset = PropDef("float", 2.5, "Offset (V)", minimum=-5, maximum=5, step=.1)
    waveform = PropDef("choice", "square", "Waveform", choices=["square", "sine", "triangle"])
    enabled = PropDef("bool", True, "Output enabled")
    # shortcut: its 50 Ω output is a limit on the current. Give it a resistance once a load has to lower the voltage.
    MOST_AMPS = .1
    voltage = current_limit = None  # it has other knobs than the supply

    @property
    def _targets(self):
        turns = [(step + .5) / AC_PHASES for step in range(AC_PHASES)]
        shape = {"square": lambda at: 1 if at < .5 else -1, "sine": lambda at: sin(tau * at),
                 "triangle": lambda at: 4 * at if at < .25 else 2 - 4 * at if at < .75 else 4 * at - 4}[self.props["waveform"]]
        return tuple(self.props["offset"] + self.props["amplitude"] / 2 * shape(at) for at in turns)

    @property
    def _peak_amps(self):
        return self.MOST_AMPS

    def __init__(self, pid, props=None):
        self._engine, self._until = None, 0  # and the cycle up to which its steps are planned
        super().__init__(pid, props)

    def terminals(self):
        return {"V~": {"label": "Signal (red)", "rail": True, "ac": True}, "GND": {"label": "Ground (black)", "ground": True}}

    def on_attached(self, engine):
        self._engine = engine

    def spec(self):
        return f"{self.props['waveform']}, {self.hertz_text()}, {self.props['amplitude']:g} Vpp, {self.props['offset']:+g} V"

    def hertz_text(self) -> str:
        hertz = self.props["frequency"]
        for size, unit in ((1e6, "MHz"), (1e3, "kHz")):
            if hertz >= size:
                return f"{hertz / size:.4g} {unit}"
        return f"{hertz:.4g} Hz"

    def tick(self, dt, cycles):
        if not self.waves:
            return
        turns = dt * self.props["frequency"]
        half = AC_PHASES // 2
        edges = (0, half) if self.props["waveform"] == "square" else range(AC_PHASES)
        if self.props["frequency"] * len(edges) <= ORDERED and self._engine is not None and self._engine.has_clock:
            # A sketch measures it, so every step comes at its own time, during the cycles that follow.
            self.ordered = True
            each = self.props["frequency"] / CLOCK_HZ  # turns in one cycle
            begin, finish = max(self._until, cycles), cycles + AHEAD
            start = self._angle + (begin - self._until) * each if self._until else self._angle
            end = start + (finish - begin) * each
            for turn in range(int(start), int(end) + 1):
                for phase in edges:
                    if start <= (at := turn + phase / AC_PHASES) < end:
                        if len(edges) == 2:  # each half of a square has one voltage, so its steps take turns for the readings
                            self._swept += 1
                            phase += self._swept // 2 % half
                        self._engine.add_scheduled(self.id, begin + round((at - start) / each), lambda phase=phase: self._go(phase))
            self._angle, self._until = end % 1.0, finish
        elif turns * AC_PHASES <= 64:
            super().tick(dt, cycles)
        else:
            # shortcut: a fast wave goes through a few of its steps in each tick, spread over the whole wave. The average is
            # right, but a capacitor that smooths it shows a slower ripple. Solve it by its steady state once that matters.
            self.ordered = False
            try:
                for left in reversed(range(MOST_STEPS)):
                    self.hub.moment = cycles - round(left * dt * CLOCK_HZ / MOST_STEPS)
                    self._swept = (self._swept + 17) % AC_PHASES
                    self._go(self._swept)
            finally:
                self.hub.moment = None
            self._angle = (self._angle + turns) % 1.0

    def on_clock_reset(self):
        super().on_clock_reset()
        self._until = 0

    def _go(self, phase):
        if self.waves:
            self.phase = phase
            self.hub.swing(self)

    def state(self):
        return {**super().state(), "wave": self.props["waveform"], "frequency_text": self.hertz_text()}

    @property
    def _settings(self):
        return self.props["frequency"], self.props["amplitude"], self.props["offset"]


STEP = .2  # of the whole wave: less than that from one step to the next is a slope
DIVISIONS = 10  # across the screen, and 8 from top to bottom
POINTS = 400
SECONDS = {f"{number} {unit}": round(number * size, 9) for unit, size in (("µs", 1e-6), ("ms", 1e-3), ("s", 1)) for number in (1, 2, 5, 10, 20, 50, 100, 200, 500)
           if number * size < .6}
VOLTS = {"100 mV": .1, "200 mV": .2, "500 mV": .5, "1 V": 1, "2 V": 2, "5 V": 5, "10 V": 10, "20 V": 20, "50 V": 50, "100 V": 100}


class OscilloscopePart(Part):
    """Draws the voltage at two inputs through time. It starts each picture where channel 1 rises through the trigger level."""
    KIND, LABEL = "oscilloscope", "Oscilloscope"
    SIZE = (360, 240)
    LIVE = "time", "volts1", "volts2", "trigger"
    MOST_VOLTS = 300.0
    time = PropDef("choice", "1 ms", "Time per division", choices=list(SECONDS))
    volts1 = PropDef("choice", "2 V", "Channel 1, volts per division", choices=list(VOLTS))
    volts2 = PropDef("choice", "2 V", "Channel 2, volts per division", choices=list(VOLTS))
    trigger = PropDef("float", 1.0, "Trigger level (V)", minimum=-50, maximum=50, step=.1)
    CHANNELS = "CH1", "CH2"

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None
        self._clear()

    def _clear(self):
        # What a channel saw, as (cycle, how, value): "level" stays, "ramp" is reached in a straight line from the one
        # before, "pwm" is (volts while on, duty, hertz), and "wave" is (volts of each step, hertz) of an AC supply.
        self._seen = {pin: deque(maxlen=40_000) for pin in self.CHANNELS}

    def terminals(self):
        return {"CH1": {"kind": "analog", "label": "Channel 1"}, "CH2": {"kind": "analog", "label": "Channel 2"},
                "GND": {"label": "Ground"}}

    def on_attached(self, engine):
        self._engine = engine

    def on_clock_reset(self):
        self._clear()

    on_rewire = on_clock_reset

    @property
    def grounded(self) -> bool:
        return self.live and (self.id, "GND") in self.hub.wired

    def _note(self, pin, net, cycles, how="level", supply=None):
        seen = self._seen[pin]
        last = seen[-1] if seen else None
        if last is not None and cycles < last[0]:
            seen.clear()
            last = None
        known = last is not None and last[1] == "wave" and last[2][1] == getattr(supply, "props", {}).get("frequency")
        if supply is not None and (known or not supply.ordered) and not self.hub.charges:
            volts = self.hub.volts((self.id, pin))
            if known:
                last[2][0][supply.phase] = volts
                return
            entry = cycles, "wave", ({supply.phase: volts}, supply.props["frequency"])
        elif net.pwm is not None:
            entry = cycles, "pwm", (net.high, *net.pwm)
        else:
            entry = cycles, how, self.hub.volts((self.id, pin))
        if last is None or entry[1:] != last[1:] and (how == "level" or last[1] not in ("level", "ramp") or abs(entry[2] - last[2]) > 1e-4):
            seen.append(entry)

    def on_net(self, pin_name, net, cycles):
        if pin_name in self._seen and not self.hub.swinging:
            self._note(pin_name, net, cycles)

    def on_swing(self, supply):
        volts = supply.levels or [0.0]
        most = STEP * (max(volts) - min(volts))
        # shortcut: with two alternating supplies in one circuit, a fast one's steps also mark what the other moves.
        for pin in self.CHANNELS if self.grounded else ():
            net = self.hub.nets[self.hub.term_net[self.id, pin]]
            if net.pwm is None:
                seen = self._seen[pin]
                smooth = seen and seen[-1][1] in ("level", "ramp") and abs(self.hub.volts((self.id, pin)) - seen[-1][2]) < most
                self._note(pin, net, self.hub._now(), "ramp" if smooth else "level", supply)

    def tick(self, dt, cycles):
        if not self.grounded or self.broken:
            return
        for pin in self.CHANNELS:  # a capacitor charges between two events, and a wire that nothing holds drifts
            net = self.hub.nets[self.hub.term_net[self.id, pin]]
            if net.pwm is None and (not (seen := self._seen[pin]) or seen[-1][1] in ("level", "ramp")):
                self._note(pin, net, cycles, "ramp")

    @staticmethod
    def _whole(steps) -> tuple:
        """The volts of all steps of a wave, where one that has not come yet is like the one before it, and what still is a slope."""
        volts = next((steps[step] for step in reversed(range(AC_PHASES)) if step in steps), 0.0)
        found = [volts := steps.get(step, volts) for step in range(AC_PHASES)]
        return found, STEP * (max(found) - min(found))

    def _reader(self, pin, since):
        """A function that gives the volts of a channel at any cycle from ``since`` on. A picture is only the end of what was seen."""
        seen = []
        for entry in reversed(self._seen[pin]):
            seen.append(entry if entry[1] != "wave" else (entry[0], "wave", (self._whole(entry[2][0]), entry[2][1])))
            if entry[0] <= since:
                break
        seen.reverse()
        starts = [entry[0] for entry in seen]

        def volts(at):
            place = bisect_right(starts, at) - 1
            if place < 0:
                return 0.0
            start, how, value = seen[place]
            if how == "pwm":
                high, duty, hertz = value
                return high if at * hertz / CLOCK_HZ % 1 < duty else 0.0
            if how == "wave":
                (steps, most), hertz = value
                step, part = divmod(at * hertz / CLOCK_HZ % 1 * AC_PHASES, 1)
                here, after = steps[int(step)], steps[int(step + 1) % AC_PHASES]
                return here + part * (after - here) if abs(after - here) < most else here
            if place + 1 < len(seen) and seen[place + 1][1] == "ramp":
                after, _, later = seen[place + 1]
                return value + (later - value) * (at - start) / (after - start)
            return value
        return volts

    def picture(self) -> dict:
        """The line of each channel that has a wire, as volts from left to right, with its reading below."""
        if not self.grounded or self.broken or self._engine is None:
            return {}
        now, span = self._engine.cpu_cycles(), SECONDS[self.props["time"]] * DIVISIONS * CLOCK_HZ
        # The rise that it starts at is up to 2.8 pictures back, and a fifth of a picture comes before that.
        readers = {pin: self._reader(pin, now - 3.1 * span) for pin in self.CHANNELS if (self.id, pin) in self.hub.wired}
        start, step = now - span, span / POINTS
        if "CH1" in readers:
            volts, level = readers["CH1"], self.props["trigger"]
            above = False
            for back in range(2 * POINTS):  # the latest rise through the level that leaves a whole picture after it
                at = now - (.8 * POINTS + back) * step
                if above and volts(at) <= level:
                    low, high = at, at + step
                    for _ in range(12):
                        middle = (low + high) / 2
                        low, high = (middle, high) if volts(middle) <= level else (low, middle)
                    start = high - .2 * span
                    break
                above = volts(at) > level
        found = {}
        for pin, volts in readers.items():
            line = [volts(start + number * step) for number in range(POINTS + 1)]
            low, high = min(line), max(line)
            middle = (low + high) / 2
            rises = [at for at in range(POINTS) if line[at] <= middle < line[at + 1]] if high - low > .02 else ()
            hertz = (len(rises) - 1) / ((rises[-1] - rises[0]) * step) * CLOCK_HZ if len(rises) > 1 else 0
            text = f"{amount(high - low, 'V')}pp" if high - low > .02 else amount(sum(line) / len(line), "V")
            found[pin] = line, text + (f"  {hertz / 1000:.3g} kHz" if hertz >= 1000 else f"  {hertz:.3g} Hz" if hertz else "")
        return found

    def state(self):
        return {"on": self.live and not self.broken, "grounded": self.grounded,
                "settings": tuple(self.props[name] for name in self.LIVE), "picture": self.picture()}


INSTRUMENTS = FunctionGeneratorPart, OscilloscopePart
CATALOG.update((part.KIND, part) for part in INSTRUMENTS)
