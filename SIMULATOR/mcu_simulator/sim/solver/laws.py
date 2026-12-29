"""What parts say about their paths, in the numbers that `core.py` works with. Each value is a typical one of its datasheet."""

from __future__ import annotations

from math import exp, log
from typing import NamedTuple

from . import core

THERMAL_VOLTS = .025865  # at 27 °C


class Law(NamedTuple):
    """How a path conducts, where a resistance alone does not say it."""
    kind: int
    numbers: tuple

    @property
    def stores(self) -> bool:
        """Whether it remembers: a charge, a current, or how far an output has moved."""
        return core.CAPACITOR <= self.kind <= core.MOTOR or self.kind == core.AMPLIFIER


def diode(volts: float, amps: float, width: float, ohms=0.0, breaks=0.0) -> Law:
    """An exponential curve: ``amps`` flow with ``volts`` across the junction, and e times as many for each ``width``.
    ``ohms`` come on top. Backward it breaks down at ``breaks`` volts, unless that is 0."""
    return Law(core.DIODE, (width, volts, amps, ohms, amps * exp(-volts / width), breaks, 1e-3, .05))


def junction(saturation: float, ideality: float, ohms: float, breaks=0.0) -> Law:
    """The same from the numbers of a SPICE model: IS, N and RS."""
    width = ideality * THERMAL_VOLTS
    return diode(width * log(1e-3 / saturation), 1e-3, width, ohms, breaks)


def simple_diode(volts: float, ohms: float) -> Law:
    """One that is only known by the volts that it loses, which count at a milliampere."""
    return diode(volts, 1e-3, min(1.6 * THERMAL_VOLTS, volts / 4), ohms)


BASE = Law(core.BASE, ())  # the path from base to emitter. The other path of the transistor has the numbers for both


def bipolar(saturation, gain, *, backward=3.0, early=100.0, crowds=.3, base=10.0, collector=.3, emitter=.2, breaks=6.5) -> Law:
    return Law(core.BIPOLAR, (saturation, gain, backward, early, crowds, base, collector, emitter, breaks, THERMAL_VOLTS))


def base_alone(transistor: Law, joined=True) -> Law:
    """What its base does without the rest, a diode. That is while its collector is ``joined`` to its emitter, or is not looked at."""
    saturation, gain, backward, _, _, base, _, emitter, breaks, width = transistor.numbers
    share = 1 / gain + (1 / backward if joined else 0)
    return junction(saturation * share, width / THERMAL_VOLTS, base + emitter, breaks)


def mosfet(square, threshold, *, slope=.005, source=.0, drain=.0, fades=.06) -> Law:
    """``square``: amps for each volt squared beyond the threshold, twice what the square law gives at one volt."""
    return Law(core.MOSFET, (square, threshold, slope, source, drain, fades))


def regulator(reference, keeps, ohms, most, *, width=.002, amps=.1) -> Law:
    return Law(core.REGULATOR, (width, reference, amps, keeps, ohms, most))


def light(amps, starts=.06) -> Law:
    """A current that light frees, whatever the voltage. With ``starts`` 0 it flows on its own, as in a photodiode."""
    return Law(core.LIGHT, (amps, starts))


def amplifier(low, high, *, hertz=1e6, slew=.5e6, most=.025, ohms=75.0) -> Law:
    return Law(core.AMPLIFIER, (6.2832 * hertz, slew, low, high, most, ohms))


def plain(ohms, volts) -> Law:
    """A resistance that also takes away these volts, which way ever its current goes."""
    return Law(core.LINEAR, (1 / ohms, volts))


def capacitor(farads, ohms) -> Law:
    return Law(core.CAPACITOR, (farads, ohms))


def coil(henries, ohms) -> Law:
    return Law(core.COIL, (henries, ohms))


def motor(ohms, henries, farads, friction) -> Law:
    """Its turning weight takes in and gives back current as a capacitor of ``farads`` would, and friction uses some up."""
    return Law(core.MOTOR, (ohms, henries, farads, friction))
