"""Timing-protocol parts: servo (pulse measurement), DHT22, HC-SR04 and PING)))
(one-wire waveforms driven through the CPU's clock-event scheduler). Also the PIR and the gas sensor."""

from __future__ import annotations

from math import exp, inf

from .base import PoweredPart, PropDef, CATALOG

FREQ = 16_000_000


def _us(us: float) -> int:
    return int(FREQ * us / 1_000_000)


class _ServoMotor(PoweredPart):
    """Power and pulse measurement shared by the position and speed models."""

    SIZE = (195, 129)
    SUPPLY_MIN, SUPPLY_MAX = 4.8, 6.0
    # FEETECH FS90 and FS90R datasheets: idle 5-6 mA, stall 0.7 A at 4.8 V and 0.8 A at 6 V.
    IDLE_AMPS = .005
    STALL_OHMS = 7.0
    RUN_AMPS = (.02, .1 / 6)  # moving without a load, as offset and slope over the supply voltage
    # Estimates: when the control chip gives up, how long it rides through a dip, and the motor's spin-up time.
    CUTOFF_VOLTS = 3.5
    HOLD_UP = .020
    SPIN_UP = .030
    PWM_HZ = 980  # below this a servo takes the pulses of a PWM signal as they are. An Uno has up to 977 Hz by itself, an ESP32 1000

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._clock_hz = FREQ
        self._strength = 1.0  # speed left at the present supply voltage
        self._back_emf = 0.0
        self._direction = 0
        self._low_time = 0.0
        self._riding = False
        self._hold(90.0)
        self._clear_signal()
        self._powered = True

    def terminals(self):
        return {"SIG": {"kind": "digital", "label": "Signal"}, **super().terminals()}

    def _clear_signal(self) -> None:
        self._rise_cycle = None
        self._last_pulse_cycle = None
        self._last_pulse_start = None
        self._signal_duty = None
        self.pulse_us = None  # the latest control pulse
        self._last_level = 0

    def on_attached(self, engine) -> None:
        self._clock_hz = engine.freq

    def _cycles(self) -> int:
        return self.hub._now() if self.hub else 0

    def on_clock_reset(self) -> None:
        self._hold(self.angle)
        self._clear_signal()
        self._back_emf = self._low_time = 0.0
        self._riding = False

    # ── motor ────────────────────────────────────────────────────────────────
    @property
    def supply_voltage(self) -> float:
        """A servo slows down below its rating and stops when its control chip gives up."""
        if self.broken:
            return 0.0
        volts = self.hub.supply_voltage(self.id) if self.hub else 5.0
        return min(volts, self.SUPPLY_MAX) if volts >= self.CUTOFF_VOLTS or self._riding else 0.0

    def _run_amps(self, volts: float) -> float:
        return self.RUN_AMPS[0] + self.RUN_AMPS[1] * volts

    def _free_emf(self, volts: float) -> float:
        """The back-EMF, and so the speed, that the unloaded motor settles at."""
        return max(0.0, volts - self._run_amps(volts) * self.STALL_OHMS)

    def load_amps(self, volts: float) -> float:
        """Supply current at this voltage: idle, moving, or the stall current while the motor starts."""
        if self.broken or volts <= 0 or (volts < self.CUTOFF_VOLTS and not self._powered):
            return 0.0
        effort = abs(self._effort(self._cycles()))
        if not effort:
            return self.IDLE_AMPS
        free = max(0.0, (volts - self._back_emf) / self.STALL_OHMS)
        if self._back_emf >= effort * self._free_emf(5.0):
            return min(self._run_amps(volts), free)
        return free

    def follow_command(self) -> None:
        """A motor that starts or turns around begins from standstill."""
        effort = self._effort(self._cycles()) if self._powered else 0.0
        direction = (effort > 0) - (effort < 0)
        if direction != self._direction:
            self._direction, self._back_emf = direction, 0.0

    def run_motor(self, volts: float, seconds: float) -> None:
        self._low_time = self._low_time + seconds if volts < self.CUTOFF_VOLTS else 0.0
        riding = self._powered and 0 < self._low_time < self.HOLD_UP
        if riding != self._riding:
            self._riding = riding
            if not riding and volts < self.CUTOFF_VOLTS:
                self._update_power()
        effort = self._effort(self._cycles()) if self._powered else 0.0
        if effort:
            settled = self._free_emf(volts)
            self._back_emf += (settled - self._back_emf) * (1 - exp(-seconds / self.SPIN_UP))
            self._back_emf = min(self._back_emf, abs(effort) * self._free_emf(5.0))

    def on_rewire(self) -> None:
        self.on_clock_reset()
        self._update_power()

    def _update_power(self) -> None:
        was_powered = self._powered
        volts = self.supply_voltage
        self._powered = volts > 0
        strength = min(1.0, self._free_emf(volts) / self._free_emf(5.0))
        if self._powered and strength != self._strength:
            self._change_strength(strength, self._cycles())
        if not self._powered:
            self.on_clock_reset()
        elif not was_powered:
            signal = self.hub.nets[self.hub.term_net[(self.id, "SIG")]]
            if signal.pwm is not None:
                self.on_net("SIG", signal, self._cycles())

    def on_net(self, pin_name, net, cycles):
        if pin_name != "SIG":
            self._update_power()
            return
        if not self._powered:
            return
        if net.pwm and net.pwm[1] > 0 and not net.shorted:
            self._clear_signal()
            duty, frequency = net.pwm
            self.pulse_us = duty / frequency * 1e6
            self._command_pwm(duty, frequency, cycles)
        else:
            self._read_edges(net.level, cycles)

    def _read_edges(self, level, cycles: int) -> None:
        if level is None:
            self._rise_cycle = None
            self._last_level = 0
            return
        if level and not self._last_level:
            self._rise_cycle = cycles
        elif not level and self._last_level and self._rise_cycle is not None:
            width_cycles = cycles - self._rise_cycle
            pulse_us = width_cycles / FREQ * 1e6
            if 100 <= pulse_us <= 3000:  # ignore non-servo glitches
                if self._last_pulse_start is not None:
                    period = self._rise_cycle - self._last_pulse_start
                    self._signal_duty = width_cycles / period if width_cycles < period <= FREQ * 0.05 else None
                self._last_pulse_start = self._rise_cycle
                self._last_pulse_cycle = cycles
                self.pulse_us = pulse_us
                self._command_pulse(pulse_us, cycles)
            self._rise_cycle = None
        self._last_level = level

    def signal_duty(self, elapsed: float) -> float | None:
        if self._last_pulse_cycle is not None and 0 <= elapsed - self._last_pulse_cycle / FREQ <= 0.05:
            return self._signal_duty
        return None

    @property
    def angle(self) -> float:
        return self._angle_at(self._cycles())

    @angle.setter
    def angle(self, angle: float) -> None:
        self._hold(angle)

    def state(self):
        return {"angle": self.angle, "powered": self._powered, "weak": self.weak}

    @property
    def weak(self) -> bool:
        return self._powered and self._strength < .9


class ServoPart(_ServoMotor):
    KIND = "servo"
    LABEL = "Servo motor"
    horn = PropDef("choice", "1 arm", "Horn", choices=["1 arm", "2 arms", "4 arms"])
    MIN_PULSE_US = 544.0
    MAX_PULSE_US = 2400.0
    DEGREES_PER_SECOND = 360.0

    def _command_pwm(self, duty: float, freq: float, cycles: int) -> None:
        if freq < self.PWM_HZ:
            if 100 <= self.pulse_us <= 3000:  # as for pulses that a sketch makes itself
                self._command_pulse(self.pulse_us, cycles)
        else:  # Preserve an ESP32's analogWrite support by reading its duty as a 20 ms pulse train.
            self._command_pulse(duty * 20_000, cycles)

    def _command_pulse(self, pulse_us: float, cycles: int) -> None:
        ratio = (pulse_us - self.MIN_PULSE_US) / (self.MAX_PULSE_US - self.MIN_PULSE_US)
        ratio = max(0.0, min(1.0, ratio))
        target = ratio * 180.0
        if target == self._target_angle:
            return
        angle = self._angle_at(cycles)
        # Spread short moves across one Servo pulse period while capping longer moves at the motor speed.
        travel = max(0.020, abs(target - angle) / self.DEGREES_PER_SECOND)
        self._pace = abs(target - angle) / travel
        self._target_angle = target
        self._move(angle, cycles)

    def _move(self, angle: float, cycles: int) -> None:
        speed = min(self._pace, self.DEGREES_PER_SECOND * self._strength)
        self._start_angle = angle
        self._start_cycle = cycles
        self._end_cycle = cycles + abs(self._target_angle - angle) / speed * self._clock_hz if speed else inf

    def _change_strength(self, strength: float, cycles: int) -> None:
        angle = self._angle_at(cycles)
        self._strength = strength
        if angle != self._target_angle:
            self._move(angle, cycles)

    def _effort(self, cycles: int) -> float:
        """The commanded speed and direction as a share of the motor's full speed."""
        if cycles >= self._end_cycle:
            return 0.0
        share = self._pace / self.DEGREES_PER_SECOND
        return share if self._target_angle > self._start_angle else -share

    def _angle_at(self, cycles: int) -> float:
        if cycles >= self._end_cycle:
            return self._target_angle
        progress = max(0, cycles - self._start_cycle) / (self._end_cycle - self._start_cycle)
        return self._start_angle + progress * (self._target_angle - self._start_angle)

    def _hold(self, angle: float) -> None:
        self._start_angle = self._target_angle = angle
        self._start_cycle = self._end_cycle = 0
        self._pace = 0.0


class ContinuousServoPart(_ServoMotor):
    KIND = "servo-360"
    LABEL = "360° servo"
    horn = PropDef("choice", "2 arms", "Horn", choices=["2 arms", "4 arms", "6 arms", "Disc"])
    NEUTRAL_US = 1500
    DEADBAND_US = 45
    FULL_SPEED_OFFSET_US = 800
    MAX_RPM = 100.0
    SIGNAL_TIMEOUT = 0.100
    RUN_AMPS = (.03, .1 / 6)

    def _command_pulse(self, pulse_us: float, cycles: int) -> None:
        if 500 <= pulse_us <= 2500:
            expires = cycles + round(self.SIGNAL_TIMEOUT * self._clock_hz)
            self._drive(self._pulse_rpm(pulse_us), cycles, expires)

    def _command_pwm(self, duty: float, freq: float, cycles: int) -> None:
        pulse_us = duty / freq * 1_000_000
        rpm = self._pulse_rpm(pulse_us) if freq < self.PWM_HZ and 500 <= pulse_us <= 2500 else 0.0
        self._drive(rpm, cycles, None)

    def _read_edges(self, level, cycles: int) -> None:
        if self._expires is None:
            self._drive(0.0, cycles, cycles)
        super()._read_edges(level, cycles)

    def _pulse_rpm(self, pulse_us: float) -> float:
        offset = self.NEUTRAL_US - pulse_us  # Positive turns clockwise on the canvas.
        speed = max(0.0, min(1.0, (abs(offset) - self.DEADBAND_US) /
                             (self.FULL_SPEED_OFFSET_US - self.DEADBAND_US)))
        return self.MAX_RPM * speed * (1 if offset >= 0 else -1)

    def _drive(self, rpm: float, cycles: int, expires: int | None) -> None:
        self._start_angle = self._angle_at(cycles)
        self._start_cycle = cycles
        self._rpm = rpm
        self._expires = expires

    def _change_strength(self, strength: float, cycles: int) -> None:
        self._start_angle = self._angle_at(cycles)
        self._start_cycle = cycles
        self._strength = strength

    def _rpm_at(self, cycles: int) -> float:
        return self._rpm if self._expires is None or cycles < self._expires else 0.0

    def _effort(self, cycles: int) -> float:
        return self._rpm_at(cycles) / self.MAX_RPM

    def _angle_at(self, cycles: int) -> float:
        end = cycles if self._expires is None else min(cycles, self._expires)
        seconds = max(0, end - self._start_cycle) / self._clock_hz
        return (self._start_angle + self._rpm * self._strength * 6 * seconds) % 360

    def _hold(self, angle: float) -> None:
        self._start_angle = angle
        self._start_cycle = self._expires = 0
        self._rpm = 0.0

    def state(self):
        cycles = self._cycles()
        return {"angle": self._angle_at(cycles), "powered": self._powered, "weak": self.weak,
                "rpm": self._rpm_at(cycles) * self._strength}


class Dht22Part(PoweredPart):
    """DHT22/AM2302 on a 1-wire style bus. Requires a pull-up on DATA
    (the MCU's internal pull-up works)."""

    KIND = "dht22"
    LABEL = "DHT22 sensor"
    LOAD_AMPS = .0015
    READINGS = "DATA",
    FAST_SIGNALS = True
    SPECS = "Measures −40 to 80 °C (±0.5) and 0 to 100 % (±2) in steps of 0.1, every 2 seconds."
    START_US = 500  # how long a sketch has to pull DATA low to ask for a reading
    EVERY = 2  # seconds; asked sooner, it repeats the last reading
    temperature = PropDef("float", 24.0, "Temperature °C", minimum=-40.0, maximum=80.0, step=0.1)
    humidity = PropDef("float", 55.0, "Humidity %", minimum=0.0, maximum=100.0, step=0.1)
    SIZE = (89, 182)

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._level = 0
        self._low_start = None
        self._bytes = [0] * 5
        self._measured = None  # the cycle of the last reading
        self._responding = False
        self.schedule = None  # engine injects: fn(delay_cycles, callback)

    def terminals(self):
        return {"DATA": {"kind": "digital", "label": "DATA"}, **super().terminals()}

    def on_attached(self, engine) -> None:
        self.schedule = lambda delay, fn: engine.add_scheduled(self.id, delay, fn)

    def on_clock_reset(self) -> None:
        self._low_start = self._measured = None
        self._finish()

    def on_net(self, pin_name, net, cycles):
        if not self.powered:
            self._low_start = self._measured = None
            self._level = 0
            if pin_name in ("VCC", "GND"):
                self._drive(None)
            return
        if pin_name != "DATA":
            return
        level = 1 if net.level else 0
        if level == 0 and self._level == 1:
            # falling edge (MCU pulled the line low → start condition)
            self._low_start = cycles
        elif level == 1 and self._level == 0 and self._low_start is not None:
            # Sketches release the line with pinMode(INPUT_PULLUP), which floats for a moment before the pull-up
            # is on, so the width counts from the falling edge.
            low_us = (cycles - self._low_start) / FREQ * 1e6
            self._low_start = None
            if low_us >= self.START_US and not self._responding:
                # release detected: begin the response waveform
                self._responding = True
                if self._measured is None or cycles - self._measured >= self.EVERY * FREQ:
                    self._measured = cycles
                    self._bytes = self._pack()
                    self._bytes.append(sum(self._bytes) & 0xFF)
                self._respond(cycles)
        self._level = level

    def reading(self) -> tuple[float, float]:
        """What it tells a sketch: the temperature and the humidity, in its own range and steps."""
        return round(self.props["temperature"], 1), round(self.props["humidity"], 1)

    def _pack(self) -> list[int]:
        """The reading as it goes over the wire, before its checksum."""
        temperature, humidity = (round(value * 10) for value in self.reading())
        size = abs(temperature)
        return [humidity >> 8, humidity & 0xFF, (0x80 if temperature < 0 else 0) | size >> 8, size & 0xFF]

    def _respond(self, start_cycle: int) -> None:
        t = start_cycle
        # After 30 us: 80 us low (we drive low), then release (pull-up takes it high) 80 us
        self.schedule(t + _us(30), lambda: self._drive(0))
        t += _us(110)
        self.schedule(t, lambda: self._drive(None))
        t += _us(80)
        for byte in self._bytes:
            for bit_i in range(7, -1, -1):
                bit = (byte >> bit_i) & 1
                self.schedule(t, lambda: self._drive(0))  # 50 us low
                t += _us(50)
                self.schedule(t, lambda: self._drive(None))  # release → high
                t += _us(70 if bit else 26)
        self.schedule(t, lambda: self._drive(0))  # ends the last bit
        self.schedule(t + _us(50), self._finish)

    def _drive(self, level):
        if self.hub is not None and (level is None or self.powered):
            self.hub.set_part_drive(self.id, "DATA", level)

    def _finish(self):
        self._responding = False
        self._drive(None)

    def on_prop(self, name, value):
        pass

    def state(self):
        return {"temperature": float(self.props.get("temperature", 24.0)),
                "humidity": float(self.props.get("humidity", 55.0)), "reading": self.reading(),
                "responding": self._responding and self.powered, "powered": self.powered}


class Dht11Part(Dht22Part):
    """The DHT22's cheaper sister: the same wire, in whole degrees and a smaller range."""

    KIND = "dht11"
    LABEL = "DHT11 sensor"
    LOAD_AMPS = .0025
    SPECS = "Measures 0 to 50 °C (±2) and 20 to 90 % (±5) in whole numbers, every second."
    START_US = 17_000  # the datasheet asks for 18 ms, and delay(18) can end a little sooner
    EVERY = 1
    SIZE = (75, 126)

    def reading(self):
        return (float(round(min(max(self.props["temperature"], 0), 50))),
                float(round(min(max(self.props["humidity"], 20), 90))))

    def _pack(self):
        temperature, humidity = map(int, self.reading())
        return [humidity, 0, temperature, 0]


class _FieldSensor(PoweredPart):
    """Looks for a target in front of it, which a person puts at a distance and an angle on the map."""
    FIELD = 2, 400, 25  # it sees from here to there, in cm, and this many degrees to each side
    LIVE = "distance", "angle", "show_control"
    distance = PropDef("float", 100.0, "Distance cm", minimum=0.0, maximum=460.0, step=1.0)
    angle = PropDef("float", 0.0, "Angle °", minimum=-40.0, maximum=40.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")

    @property
    def seen(self) -> bool:
        """Whether the target is inside the field."""
        near, far, side = self.FIELD
        return near <= self.props["distance"] <= far and abs(self.props["angle"]) <= side

    def place(self) -> dict:
        return {"distance": float(self.props["distance"]), "angle": float(self.props["angle"]), "seen": self.seen}


class Hcsr04Part(_FieldSensor):
    """HC-SR04 ultrasonic ranger: TRIG pulse in, ECHO pulse out."""

    KIND = "hcsr04"
    LABEL = "Ultrasonic HC-SR04"
    LOAD_AMPS = .015
    READINGS = "ECHO",
    FAST_SIGNALS = True
    SUPPLY_MIN = 4.5
    SIZE = (255, 142)
    HOLD_OFF, SILENCE = 500, 38_000  # µs from the trigger to the echo, and how long the echo is when nothing answers

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self._level = 0
        self._trig_rise = None
        self._echoing = False
        self.pings = 0
        self.schedule = None

    def terminals(self):
        return {"TRIG": {"kind": "digital", "label": "Trig"},
                "ECHO": {"kind": "digital", "label": "Echo"}, **super().terminals()}

    def on_attached(self, engine) -> None:
        self.schedule = lambda delay, fn: engine.add_scheduled(self.id, delay, fn)

    def on_clock_reset(self) -> None:
        self.pings = 0
        self._trig_rise = None
        self._echo_end()

    def on_net(self, pin_name, net, cycles):
        if not self.powered:
            self._trig_rise = None
            self._level = 0
            if pin_name in ("VCC", "GND"):
                self.hub.set_part_drive(self.id, "ECHO", None)
            return
        if pin_name != "TRIG":
            if self.drives.get("ECHO") is None:
                self._echo_end()  # it holds its output low between two echoes
            return
        self._follow(1 if net.level else 0, cycles)

    def _follow(self, level, cycles) -> None:
        """Fire after a pulse of 10 µs at the trigger."""
        if level and not self._level:
            self._trig_rise = cycles
        elif not level and self._level and self._trig_rise is not None:
            width_us = (cycles - self._trig_rise) / FREQ * 1e6
            self._trig_rise = None
            if width_us >= self.TRIGGER_US and not self._echoing:
                self._echoing = True
                self.pings += 1
                self._fire(cycles)
        self._level = level

    TRIGGER_US = 8

    @property
    def echo_us(self) -> float:
        """How long the echo lasts: 58 µs for each centimetre."""
        return self.props["distance"] * 58.0 if self.seen else self.SILENCE

    def _fire(self, trig_cycle: int) -> None:
        echo_start = trig_cycle + _us(self.HOLD_OFF)
        self.schedule(echo_start, lambda: self.powered and self.hub.set_part_drive(self.id, "ECHO", 1))
        self.schedule(echo_start + _us(self.echo_us), self._echo_end)

    def _echo_end(self):
        if self.hub is not None:
            self.hub.set_part_drive(self.id, "ECHO", 0 if self.powered else None)
        self._echoing = False

    def state(self):
        return {**self.place(), "echoing": self._echoing and self.powered, "powered": self.powered}


class PingPart(Hcsr04Part):
    """The three-pin one that Parallax sells as PING))): one signal pin takes the trigger and gives the echo."""
    KIND = "ping"
    LABEL = "Ultrasonic 3-pin"
    LOAD_AMPS = .030
    READINGS = "SIG",
    FIELD = 2, 300, 25
    SIZE = (270, 150)
    HOLD_OFF, SILENCE, TRIGGER_US = 750, 18_500, 2

    def terminals(self):
        return {"SIG": {"kind": "digital", "label": "Signal"}, **PoweredPart.terminals(self)}

    def on_clock_reset(self):
        self._level, self.pings = 0, 0
        self._trig_rise = None
        self._let_go()

    def on_net(self, pin_name, net, cycles):
        if not self.powered:
            self._level, self._trig_rise = 0, None
            if pin_name in ("VCC", "GND") and self._echoing:
                self._let_go()
        elif pin_name == "SIG" and not self._echoing:
            self._follow(1 if net.level else 0, cycles)

    def _fire(self, trig_cycle):
        """It holds the wire low until the echo starts, so the board has time to turn its pin into an input."""
        start = trig_cycle + _us(self.HOLD_OFF)
        end = start + _us(self.echo_us)
        for at, level in (trig_cycle + _us(5), 0), (start, 1), (end, 0):
            self.schedule(at, lambda level=level: self.powered and self.hub.set_part_drive(self.id, "SIG", level))
        self.schedule(end + _us(200), self._let_go)

    def _let_go(self):
        self._echoing = False
        if self.hub is not None:
            self.hub.set_part_drive(self.id, "SIG", None)


class PirPart(_FieldSensor):
    """HC-SR501: OUT is HIGH for a while after something warm moved in front of it. Its two trimmers set how far it sees
    and for how long OUT stays HIGH."""
    KIND = "pir"
    LABEL = "PIR motion sensor"
    LOAD_AMPS = .0005
    READINGS = "OUT",
    SUPPLY_MIN, SUPPLY_MAX = 4.5, 20.0
    FAR = 700
    LIVE = "distance", "angle", "reach", "hold", "show_control"
    distance = PropDef("float", 300.0, "Distance cm", minimum=0.0, maximum=700.0, step=1.0)
    angle = PropDef("float", 0.0, "Angle °", minimum=-70.0, maximum=70.0, step=1.0)
    reach = PropDef("float", 6.0, "Sensitivity, sees up to (m)", minimum=3.0, maximum=7.0, step=.1)
    hold = PropDef("float", 3.0, "Time, stays on (s)", minimum=.5, maximum=300.0, step=.1)
    SIZE = (190, 150)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._left = 0.0  # seconds until OUT goes LOW

    @property
    def FIELD(self):  # noqa: N802  The other sensors see equally far all the time.
        return 10, 100 * self.props["reach"], 50

    def terminals(self):
        found = PoweredPart.terminals(self)
        return {"VCC": {**found["VCC"], "label": "VCC (5 V)"}, "OUT": {"kind": "digital", "label": "Output"}, "GND": found["GND"]}

    def pin_drive(self, pin):
        return (int(self._left > 0), 3.3) if pin == "OUT" and self.powered else (None, None)

    def _changed(self):
        if self.hub is not None:
            self.hub.outputs_changed(self.id, ("OUT",))

    def on_prop(self, name, value):
        if name in ("distance", "angle") and self.seen and self.powered and self.live:
            before, self._left = self._left, self.props["hold"]
            if before <= 0:
                self._changed()

    def on_net(self, pin_name, net, cycles):
        if pin_name != "OUT":
            self.on_rewire()

    def on_rewire(self):
        if not self.powered:
            self._left = 0.0
        self._changed()

    def on_clock_reset(self):
        self._left = 0.0
        self._changed()

    def tick(self, dt, cycles):
        if self._left > 0:
            self._left -= dt
            if self._left <= 0:
                self._left = 0.0
                self._changed()

    def state(self):
        return {**self.place(), "motion": self._left > 0, "powered": self.powered}


class GasSensorPart(PoweredPart):
    """An MQ-2 on its module. AO rises with smoke, LPG or propane, and DO goes LOW above the threshold of its trimmer."""
    KIND = "gas"
    LABEL = "Gas sensor MQ-2"
    LOAD_AMPS = .160  # nearly all of it for the heater
    READINGS = "AO", "DO"
    SUPPLY_MIN = 4.5
    SIZE = (195, 135)
    LIVE = "ppm", "threshold", "show_control"
    ppm = PropDef("float", 0.0, "Gas (ppm)", minimum=0.0, maximum=10_000.0, step=10.0)
    threshold = PropDef("float", 2.0, "DO goes LOW above (V)", minimum=0.0, maximum=5.0, step=.1)
    show_control = PropDef("bool", False, "Show control")
    LOAD_OHMS, CLEAN_OHMS = 5000.0, 98_000.0

    def terminals(self):
        return {"AO": {"kind": "analog", "label": "AO (analog)"}, "DO": {"kind": "digital", "label": "DO (LOW with gas)"}, **super().terminals()}

    @property
    def volts(self) -> float:
        """Its datasheet's curve for LPG, on a load resistor of 5 kΩ."""
        ppm = self.props["ppm"]
        ohms = min(self.CLEAN_OHMS, 10_000 * (ppm / 574.25) ** -.45) if ppm else self.CLEAN_OHMS
        return self.supply_voltage * self.LOAD_OHMS / (self.LOAD_OHMS + ohms)

    def pin_drive(self, pin):
        return (int(self.volts <= self.props["threshold"]), self.supply_voltage) if pin == "DO" and self.powered else (None, None)

    def _apply(self):
        if self.hub is not None:
            self.hub.set_part_analog(self.id, "AO", self.volts if self.powered else None)
            self.hub.outputs_changed(self.id, ("DO",))

    def on_prop(self, name, value):
        self._apply()

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            self._apply()

    def on_rewire(self):
        self._apply()

    def state(self):
        return {"ppm": float(self.props["ppm"]), "volts": self.volts if self.powered else 0.0, "powered": self.powered,
                "alarm": self.powered and self.volts > self.props["threshold"]}


CATALOG.update({
    ServoPart.KIND: ServoPart,
    ContinuousServoPart.KIND: ContinuousServoPart,
    Dht11Part.KIND: Dht11Part,
    Dht22Part.KIND: Dht22Part,
    Hcsr04Part.KIND: Hcsr04Part,
    PingPart.KIND: PingPart,
    PirPart.KIND: PirPart,
    GasSensorPart.KIND: GasSensorPart,
})
