"""Build a logical wiring diagram around the selected MCU."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from hashlib import blake2s
import json

from src.modules.sketch_tool_assets import ASSET_ROOT

from .boards import ESP32_DOIT, logical_pin_label, reference_header
from .pin_comments import group_name


_GRAPHICS = ASSET_ROOT / "vendor/wokwi-parts-1.9.2.json"
UNO_R3 = ("atmelavr", "uno")
_MCU_GRAPHICS = {UNO_R3: "wokwi-arduino-uno", ESP32_DOIT: "wokwi-esp32-devkit-v1"}
_UNO_PIN_LABELS = {
    **{str(index): f"D{index}" for index in range(14)},
    "A5.2": "SCL", "A4.2": "SDA", "3.3V": "3V3",
    "GND.1": "GND (digital)", "GND.2": "GND (power 1)", "GND.3": "GND (power 2)",
}
_UNO_PIN_KEYS = {label: pin for pin, label in _UNO_PIN_LABELS.items()}
_LIBRARY_GROUPS = {
    "wokwi-dht22": "sensor", "chip-dht": "sensor", "wokwi-servo": "driver",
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
    if not profile:
        return (GroundSocket("GND", "GND (logical)", "right"),)
    sockets = []
    for side, name, pins in (("left", profile.left_name, profile.left), ("right", profile.right_name, profile.right)):
        ground_indexes = [index for index, pin in enumerate(pins, 1) if pin.label == "GND"]
        for ordinal, index in enumerate(ground_indexes, 1):
            qualifier = f"pin {index} (GND)" if name in {"J1", "J2", "J3"} else (
                f"GND {ordinal}" if len(ground_indexes) > 1 else "GND"
            )
            sockets.append(GroundSocket(f"gnd-{side}-{index}", f"{name} · {qualifier}", side))
    return tuple(sockets) or (GroundSocket("GND", "GND (logical)", "right"),)


@lru_cache(maxsize=1)
def _physical_pins():
    return {row["type"]: tuple(row["pins"]) for row in json.loads(_GRAPHICS.read_text(encoding="utf-8"))
            if row["type"] in _MCU_GRAPHICS.values()}


def _stable_id(prefix, value):
    return prefix + blake2s(value.encode("utf-8"), digest_size=8).hexdigest()


def _part(part_id, kind, label, pins, group):
    return {"id": part_id, "type": kind, "label": label, "pins": list(pins), "style": group}


def _board_port(ref, board, profile, graphic, header):
    if graphic == "wokwi-arduino-uno":
        key = _UNO_PIN_KEYS.get(header.label, header.label) if header else None
        return key, header.label if header else "", None
    if graphic == "wokwi-esp32-devkit-v1":
        return (header.label, header.label, None) if header else (None, "", None)
    if header is None and (profile is not None or ref.number is None):
        return None, "", None
    label = header.label if header else logical_pin_label(ref, board)
    side = "left" if profile and header in profile.left else "right"
    return _stable_id("pin-", label), label, side


def _header_positions(profile):
    for side, pins in (("left", profile.left), ("right", profile.right)):
        for index, header in enumerate(pins, 1):
            if header.label == "GND":
                pin = f"gnd-{side}-{index}"
            elif header.number is not None:
                pin = _stable_id("pin-", header.label)
            else:
                pin = f"{side}-{index}"
            yield pin, header.label, side


def sketch_diagram(references, board, ground_by_device=None):
    """Connect sketch signals and assign each device's ground to a board socket."""
    graphic = _MCU_GRAPHICS.get(board.target) if board else None
    profile = board.pinout if board else None
    esp32_pcb = board and not graphic and (board.generic_esp32 or (profile and profile.numbering == "esp"))
    sockets = ground_sockets(board)
    socket_names = {socket.pin for socket in sockets}
    ground_by_device = ground_by_device or {}
    pin_labels, pin_numbers, pin_sides, used = {}, {}, {}, []
    uses = defaultdict(list)
    for ref in references:
        header = reference_header(ref, profile)
        port, label, side = _board_port(ref, board, profile, graphic, header)
        if port is not None and port not in pin_labels:
            pin_labels[port] = label
            pin_sides[port] = side
            used.append(port)
            number = header.number if header else ref.number
            if number is not None:
                pin_numbers[port] = number
        if ref.part:
            uses[(ref.part.kind, ref.part.instance)].append((ref.part, port))

    name = profile.center if profile else board.label if board else "Sketch MCU"
    if graphic:
        pins = _physical_pins()[graphic]
        name = "Arduino Uno R3" if board.target == UNO_R3 else "DOIT ESP32 DEVKIT V1"
        pin_labels = {**_UNO_PIN_LABELS, **pin_labels} if board.target == UNO_R3 else pin_labels
    elif esp32_pcb and profile:
        name = profile.name
        pins = []
        for pin, label, side in _header_positions(profile):
            pins.append(pin)
            pin_labels[pin] = label
            pin_sides[pin] = side
    else:
        pins = [*used, *(socket.pin for socket in sockets)]
    for socket in sockets:
        pin_labels[socket.pin] = socket.label
        pin_sides[socket.pin] = socket.side
    device = _part("mcu", graphic or ("esp32-board" if esp32_pcb else "chip-board"), name, pins, "board")
    device.update(mcu=True, pinLabels=pin_labels, pinNumbers=pin_numbers, pinSides=pin_sides, usedPins=used,
                  groundPins=[socket.pin for socket in sockets])
    if esp32_pcb:
        device["moduleLabel"] = profile.center if profile else "ESP32"
        if profile:
            device["headers"] = {"left": profile.left_name, "right": profile.right_name}
            device["caption"] = f"{len(pins)} pins"
        else:
            device["caption"] = "Logical GPIO layout"

    diagram = {"parts": [device], "connections": [], "series": {}, "warnings": []}
    sinks_by_socket = defaultdict(list)
    for key, entries in list(uses.items())[:60]:
        signals = defaultdict(set)
        first = entries[0][0]
        group = first.group or _LIBRARY_GROUPS.get(first.kind, "module")
        labelled_grounds = {use.ground for use, _ in entries}
        return_pin = first.ground if len(labelled_grounds) == 1 else None
        if len(labelled_grounds) != 1:
            diagram["warnings"].append(f"{first.instance}: ground labels disagree")
        for use, port in entries:
            signals[use.terminal].add((port, use.resistance))
        part_id = _stable_id("device-", "\0".join(key))
        terminals = list(signals)
        if return_pin is not None:
            if return_pin in signals:
                diagram["warnings"].append(f"{first.instance}: one terminal is used for both signal and ground")
                return_pin = None
            else:
                terminals.append(return_pin)
        part = _part(part_id, "chip-terminal-block", first.name, terminals, group)
        part.update(caption=first.instance, groupLabel=group_name(group), groundPin=return_pin,
                    pinSides={terminal: "right" if terminal == return_pin else "left" for terminal in terminals})
        diagram["parts"].append(part)
        if return_pin:
            socket = ground_by_device.get(part_id)
            sinks_by_socket[socket if socket in socket_names else sockets[0].pin].append(f"{part_id}:{return_pin}")
        for terminal, matches in signals.items():
            port, resistor = next(iter(matches))
            if len(matches) != 1 or port is None:
                diagram["warnings"].append(f"{first.instance} · {terminal}: signal pin is unresolved or ambiguous")
                continue
            start, end = f"mcu:{port}", f"{part_id}:{terminal}"
            diagram["connections"].append([start, end])
            if resistor is not None:
                diagram["series"][end] = resistor
    if len(uses) > 60:
        diagram["warnings"].append(f"{len(uses) - 60} additional components exceed the schematic view limit")
    diagram["grounds"] = [{"source": f"mcu:{socket.pin}", "sinks": sinks_by_socket[socket.pin]}
                          for socket in sockets if socket.pin in sinks_by_socket]
    return diagram
