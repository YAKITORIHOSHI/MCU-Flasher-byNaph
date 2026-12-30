"""What the Inspector says about the parts whose card is one line of words."""

from __future__ import annotations

import re

from sim.parts.coils import BARE_RELAYS
from sim.parts.keypads import KEYPADS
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


def _transformer(part):
    if part.broken:
        return "Its windings have burned. Check its voltage and its power, then press Reset."
    ratio = part.ratio
    turns = f"{ratio:.4g}:1" if ratio >= 1 else f"1:{1 / ratio:.4g}"
    if not (found := part.readings()):
        return f"{part.spec()}\n{turns} turns"
    if part.gets_dc:
        return "Gets direct current, which no transformer passes on. Its primary only warms up."
    texts = [f"{name}: {amount(volts, 'V')} AC, {amount(amps, 'A')}" for name, (volts, amps) in zip(
        ("Primary", "Secondary") if len(found) == 2 else ("Primary", "3 to CT", "CT to 4"), found.values())]
    return "\n".join([*texts, f"{turns} turns · {amount(part.watts, 'W')} of heat"])


def _vibration(part):
    return BURNED if part.broken else IDLE if not part.live else "Vibrates" if part.state()["shake"] > .02 else "Stands still"


def _relay(part):
    if part.broken or not part.live:
        return BURNED if part.broken else IDLE
    contact = "NO" if part.on else "NC"
    return f"{'On' if part.on else 'Off'}: COM connects to {contact}\n{amount(part.coil_volts, 'V')} at its coil, which needs 5 V"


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


def _path(file) -> str:
    """A path that can go on in the next line after each folder and each part of a long name."""
    return re.sub(r"([\\/_.\-])", "\\1\u200b", str(file))


def _slot(part, state) -> str:
    """One line on the card in a slot, or on why there is none."""
    if state["problem"]:
        return state["problem"]
    if not state["card"]:
        return f"{part.props['card']} · {part.props['capacity']} GB, FAT32"
    used = f"{state['reads']:,} sectors read, {state['writes']:,} written" if state["reads"] or state["writes"] else "Waits for the sketch"
    full = "\nThe drive is almost full, so the card takes nothing more." if state["full"] else ""
    return f"{used}\n{state['bytes'] / 1e6:.1f} MB on this computer: {_path(state['file'])}{full}"


def _card_module(part):
    state = part.state()
    return _slot(part, state) if part.powered or not part.live else "Connect 3.3 V or 5 V and GND"


def _touch_tft(part):
    state = part.state()
    if not part.live:
        return f"{IDLE}\nCard: {_slot(part, state)}"
    if not part.powered:
        return "Connect 3.3 V and GND"
    lines = [f"ILI9341 · 240×320 · SPI\n{part.refresh_rate} Hz refresh rate · {part.fps} FPS"]
    if part.backlight < .02:
        lines.append("The backlight is off. Connect LED to 3.3 V.")
    lines.append("Touched at {} · {}".format(*state["touched"]) if state["touched"] else "Press the glass to touch it")
    return "\n".join([*lines, f"Card: {_slot(part, state)}"])


def _dip(part):
    on = [str(number) for number, lever in enumerate(part.state()["on"], 1) if lever]
    return f"On: {', '.join(on) or 'none'}. A click on a lever moves it."


def _keypad(part):
    if not part.live:
        return IDLE
    pins = {key: f"{key} joins {row} and {column}" for row, column, key in part.contacts}
    return ", ".join(pins[key] for key in part.down) or "Press a key on the map. A right click keeps it down."


READOUTS = {
    "sd-card": _card_module, "tft-touch": _touch_tft,
    "light-bulb": _bulb, "inductor": _inductor, "transformer": _transformer,
    "image": lambda part: "Drag its corner to resize it." if part.props["picture"] else "Copy a picture anywhere, then press Ctrl+V here.",
    "drawing": lambda part: "Double-click it to draw on it again.", "vibration-motor": _vibration, "stepper": _stepper,
    "uln2003": _driver, "stepper-set": _driver, "usb-cable": _cable,
    **{part.KIND: _relay for part in BARE_RELAYS}, **{part.KIND: _pixels for part in NEOPIXELS}, **{part.KIND: _dip for part in DIP_SWITCHES},
    **{part.KIND: _keypad for part in KEYPADS},
}
