"""Build the bounded schematic model from sketch signals and board headers."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import blake2s

from .boards import ESP32_DOIT, logical_pin_label, reference_header
from .pin_comments import group_name


UNO_R3 = ("atmelavr", "uno")
_MAX_LOGICAL_PINS = 64
_MAX_DEVICES = 60
_MAX_TERMINALS = 16
_MAX_CONNECTIONS = 240
# The ESP32-S3 boards' onboard RGB LED (an SMD NeoPixel): GPIO48 on DevKitC-1 v1.0, GPIO38 on v1.1 and on
# Octal WROOM-2 boards. The core names it RGB_BUILTIN (LED_BUILTIN too) and drives GPIO48.
_ONBOARD_RGB_PINS = (38, 48)
_ONBOARD_RGB_NAMES = {"RGB_BUILTIN", "LED_BUILTIN", "BUILTIN_LED", "PIN_RGB_LED", "PIN_NEOPIXEL"}
_LIBRARY_GROUPS = {
    "DHT11": "sensor", "DHT22": "sensor", "chip-dht": "sensor", "wokwi-servo": "driver",
    "wokwi-lcd1602": "display", "chip-ssd1306": "display", "wokwi-neopixel": "output",
    "chip-onewire": "bus", "chip-i2c": "bus", "chip-spi": "bus", "chip-uart": "bus", "chip-stepper-driver": "driver",
}


@dataclass(frozen=True)
class GroundSocket:
    pin: str
    label: str
    side: str


def ground_sockets(board):
    if board and board.target == UNO_R3:
        return (
            GroundSocket("GND.1", "Digital header · GND", "top"),
            GroundSocket("GND.2", "Power header · GND 1", "bottom"),
            GroundSocket("GND.3", "Power header · GND 2", "bottom"),
        )
    if board and board.target == ESP32_DOIT:
        return (
            GroundSocket("GND.1", "Right header · GND", "right"),
            GroundSocket("GND.2", "Left header · GND", "left"),
        )
    profile = board.pinout if board else None
    sockets = []
    if profile:
        for side, name, pins in (("left", profile.left_name, profile.left),
                                 ("right", profile.right_name, profile.right)):
            ground_indexes = [index for index, pin in enumerate(pins, 1) if pin.label == "GND"]
            for ordinal, index in enumerate(ground_indexes, 1):
                qualifier = f"pin {index} (GND)" if name in {"J1", "J2", "J3"} else (
                    f"GND {ordinal}" if len(ground_indexes) > 1 else "GND"
                )
                sockets.append(GroundSocket(f"gnd-{side}-{index}", f"{name} · {qualifier}", side))
    return tuple(sockets) or (GroundSocket("GND", "GND (logical)", "right"),)


def default_ground_socket(sockets, header="right"):
    """The lowest socket on the header that carries the part's signals, else on the right one, else the
    bottom header's nearest the parts, else the first. A ground from there crosses none of their signal rows."""
    for side in (header, "right", "bottom"):
        facing = [socket for socket in sockets if socket.side == side]
        if facing:
            return facing[-1]
    return sockets[0]


def _stable_id(prefix, value):
    return prefix + blake2s(value.encode("utf-8"), digest_size=8).hexdigest()


def _header_pins(board, profile):
    uno = board.target == UNO_R3
    headers = (("top", profile.left[::-1]), ("bottom", profile.right)) if uno else (
        ("left", profile.left), ("right", profile.right))
    for side, pins in headers:
        ground = 0
        for index, pin in enumerate(pins, 1):
            if pin.label == "GND":
                ground += 1
                if uno:
                    key = f"GND.{ground + (side == 'bottom')}"
                elif board.target == ESP32_DOIT:
                    key = "GND.1" if side == "right" else "GND.2"
                else:
                    key = f"gnd-{side}-{index}"
            elif uno and pin.label.startswith("D") and pin.number is not None:
                key = str(pin.number)
            else:
                key = _stable_id("pin-", pin.label) if pin.number is not None else f"{side}-{index}"
            yield key, pin, side


def _drives_onboard_rgb(ref):
    """A write to the ESP32-S3 board's own RGB LED, rather than to a part wired to a header."""
    if (ref.pin_alias or ref.argument) in _ONBOARD_RGB_NAMES:
        return True
    return ref.number in _ONBOARD_RGB_PINS and ref.part is not None and ref.part.kind == "wokwi-neopixel"


def sketch_diagram(references, board, ground_by_device=None):
    """Connect sketch signals and assign each device's ground to a board socket."""
    profile = board.pinout if board else None
    esp_model = board.esp_model if board else None
    sockets = ground_sockets(board)
    socket_names = {socket.pin for socket in sockets}
    ground_by_device = ground_by_device or {}
    pin_labels, pin_numbers, pin_sides, used = {}, {}, {}, {}
    header_keys = {}
    if profile:
        for key, pin, side in _header_pins(board, profile):
            header_keys[pin] = key
            pin_labels[key] = pin.label
            pin_sides[key] = side
            if pin.number is not None:
                pin_numbers[key] = pin.number
    uses = defaultdict(list)
    skipped_pins = False
    onboard = []  # Writes to the board's own RGB LED: drawn lit on the board, with no wire.
    for ref in references:
        if esp_model == "ESP32-S3" and _drives_onboard_rgb(ref):
            onboard.append(ref)
            continue
        port = None
        if profile:
            port = header_keys.get(reference_header(ref, profile))
        elif ref.number is not None:
            label = logical_pin_label(ref, board)
            key = _stable_id("pin-", label)
            if key in pin_labels or len(pin_labels) < _MAX_LOGICAL_PINS:
                port = key
                pin_labels[key] = label
                pin_sides[key] = "right"
                pin_numbers[key] = ref.number
            else:
                skipped_pins = True
        if port is not None:
            used[port] = None
        if ref.part:
            uses[(ref.part.kind, ref.part.instance)].append((ref.part, port))

    pin_titles = {socket.pin: socket.label for socket in sockets}
    for socket in sockets:
        pin_labels.setdefault(socket.pin, "GND")
        pin_sides[socket.pin] = socket.side
    if esp_model and profile is None and board.pin_count:
        # Fill the right header first to keep leads short. Keep all sketch pins
        # on the PCB when the logical map spans both headers.
        right_rows = max(board.pin_count // 2, (len(pin_labels) + 1) // 2)
        signal_pins = [pin for pin in pin_labels if pin not in pin_titles]
        for pin in signal_pins[right_rows - len(sockets):]:
            pin_sides[pin] = "left"
    name = profile.name if profile else board.label if board else "Sketch GPIO"
    board_type = "esp32-board" if esp_model else "uno-board" if board and board.target == UNO_R3 else "chip-board"
    board_part = {
        "id": "mcu", "type": board_type, "label": name, "pins": list(pin_labels), "style": "board",
        "pinLabels": pin_labels, "pinTitles": pin_titles, "pinNumbers": pin_numbers, "pinSides": pin_sides,
        "usedPins": list(used), "groundPins": list(pin_titles), "logical": profile is None,
    }
    octal = bool(getattr(board, "octal", False))
    if esp_model:
        count = len(pin_labels) if profile else board.pin_count
        board_part.update(moduleLabel=esp_model, headerCount=count, rgbLed=esp_model == "ESP32-S3")
        if onboard:
            numbers = sorted({ref.number for ref in onboard if ref.number is not None})
            board_part.update(rgbLedLit=True, rgbLedPin=f"GPIO{numbers[0]}" if numbers else (
                "GPIO38" if octal else "GPIO48"))

    warnings = []
    if skipped_pins:
        warnings.append(f"Only the first {_MAX_LOGICAL_PINS} logical GPIOs are shown.")
    if octal and any(ref.number != 38 for ref in onboard):
        warnings.append("This Octal (WROOM-2) board's onboard RGB LED is on GPIO38: GPIO47 and GPIO48 run at "
                        "1.8 V there. RGB_BUILTIN and LED_BUILTIN drive GPIO48, so write rgbLedWrite(38, r, g, b).")
    elif board_part.get("rgbLed") and (profile or onboard) and not octal:
        warnings.append("The onboard RGB LED uses GPIO48 on the original DevKitC-1 and GPIO38 on v1.1.")
    diagram = {"parts": [board_part], "connections": [], "series": {}, "warnings": warnings}
    sinks_by_socket = defaultdict(list)
    skipped_connections = False
    for key, entries in list(uses.items())[:_MAX_DEVICES]:
        signals = defaultdict(set)
        first = entries[0][0]
        group = first.group or _LIBRARY_GROUPS.get(first.kind, "module")
        grounds = {use.ground for use, _ in entries}
        return_pin = first.ground if len(grounds) == 1 else None
        if len(grounds) != 1:
            warnings.append(f"{first.instance}: ground labels disagree")
        for use, port in entries:
            signals[use.terminal].add((port, use.resistance))
        if return_pin in signals:
            warnings.append(f"{first.instance}: one terminal is used for both signal and ground")
            return_pin = None
        part_id = _stable_id("device-", "\0".join(key))
        terminals = list(signals)[:_MAX_TERMINALS]
        if len(signals) > _MAX_TERMINALS:
            warnings.append(f"{first.instance}: only the first {_MAX_TERMINALS} signal terminals are shown.")
        part = {
            "id": part_id, "type": first.kind, "label": first.name, "pins": terminals.copy(), "style": group,
            "caption": first.instance, "groupLabel": group_name(group), "groundPin": return_pin,
        }
        diagram["parts"].append(part)
        if return_pin:
            part["pins"].append(return_pin)
            socket = ground_by_device.get(part_id)
            if socket not in socket_names:
                headers = [pin_sides[port] for _, port in entries if port is not None]
                on_left = headers.count("left") > headers.count("right")
                socket = default_ground_socket(sockets, "left" if on_left else "right").pin
            sinks_by_socket[socket].append(f"{part_id}:{return_pin}")
        for terminal in terminals:
            matches = signals[terminal]
            port, resistance = next(iter(matches))
            if len(matches) != 1 or port is None:
                warnings.append(f"{first.instance} · {terminal}: signal pin is unresolved or ambiguous")
                continue
            if len(diagram["connections"]) >= _MAX_CONNECTIONS:
                skipped_connections = True
                continue
            start, end = f"mcu:{port}", f"{part_id}:{terminal}"
            diagram["connections"].append([start, end])
            if resistance is not None:
                diagram["series"][end] = resistance
    if len(uses) > _MAX_DEVICES:
        warnings.append(f"Only the first {_MAX_DEVICES} components are shown.")
    if skipped_connections:
        warnings.append(f"Only the first {_MAX_CONNECTIONS} signal connections are shown.")
    diagram["grounds"] = [{"source": f"mcu:{socket.pin}", "sinks": sinks_by_socket[socket.pin]}
                          for socket in sockets if socket.pin in sinks_by_socket]
    return diagram
