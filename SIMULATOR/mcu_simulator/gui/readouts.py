"""What the Inspector says about the parts whose card is one line of words."""

from __future__ import annotations

from sim.parts.coils import BARE_RELAYS
from sim.parts.meter import amount
from sim.parts.neopixels import NEOPIXELS
from sim.parts.switches import DIP_SWITCHES

IDLE = "Off. Press Play to see live values."
BURNED = "Burned out. Correct the circuit, then press Reset."


def _bulb(part):
    light = part.state()["light"]
    if part.broken:
        return "Its filament is gone. Give it its rated voltage, then press Reset."
    if not part.live:
        return part.spec()
    return f"{round(100 * light)}% bright · {amount(part.taken, 'W')}" if light else "Dark"


def _inductor(part):
    if part.broken:
        return "Its wire has melted. Check its current rating, then press Reset."
    return part.spec() + (f"\n{amount(part.amps, 'A')} flows through it" if part.live else "")


def _vibration(part):
    return BURNED if part.broken else IDLE if not part.live else "Vibrates" if part.state()["shake"] > .02 else "Stands still"


def _relay(part):
    if part.broken or not part.live:
        return BURNED if part.broken else IDLE
    contact = "NO" if part.on else "NC"
    return f"{'On' if part.on else 'Off'}: COM connects to {contact}\n{amount(part.coil_volts, 'V')} at its coil, which needs 5 V and a transistor"


def _stepper(part):
    if part.broken or not part.live:
        return BURNED if part.broken else IDLE
    return f"{part.state()['angle'] % 360:.1f}° · {' '.join(name for name, on in zip('1234', part.state()['coils']) if on) or 'no coil'} on"


def _driver(part):
    state = part.state()
    if not part.live or not part.powered:
        return "Connect 5 V to + and GND to −" if part.live else IDLE
    lit = " ".join(name for name, on in zip("ABCD", state["on"]) if on) or "none"
    return (f"{state['angle'] % 360:.1f}° · " if "angle" in state else "") + f"LEDs lit: {lit}"


def _pixels(part):
    if not part.live or not part.powered:
        return "Connect 5 V and GND" if part.live else IDLE
    colors = part.colors
    lit = [colors[at:at + 3] for at in range(0, len(colors), 3) if any(colors[at:at + 3])]
    if part.COUNT == 1:
        return "Red {1} · Green {0} · Blue {2}".format(*lit[0]) if lit else "Off"
    return f"{len(lit)} of {part.COUNT} lit" if lit else "Off"


def _cable(part):
    if not part.live:
        return part.spec()
    return f"{amount(part.state()['volts'], 'V')} at {amount(part.amps, 'A')}"


def _dip(part):
    on = [str(number) for number, lever in enumerate(part.state()["on"], 1) if lever]
    return f"On: {', '.join(on) or 'none'}. A click on a lever moves it."


READOUTS = {
    "light-bulb": _bulb, "inductor": _inductor, "vibration-motor": _vibration, "stepper": _stepper,
    "uln2003": _driver, "stepper-set": _driver, "usb-cable": _cable,
    **{part.KIND: _relay for part in BARE_RELAYS}, **{part.KIND: _pixels for part in NEOPIXELS}, **{part.KIND: _dip for part in DIP_SWITCHES},
}
