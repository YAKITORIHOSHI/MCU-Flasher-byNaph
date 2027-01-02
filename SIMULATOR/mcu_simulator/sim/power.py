"""Resolve the supported board supplies from the circuit's wired nets."""

from collections import defaultdict
from dataclasses import dataclass

from .pinhub import MCU, RAIL_VOLTS, board_pin

USB_VOLTS = 5.0
ESP_USB_AMPS = 2.0
# The 5V pin. From 4.0 V a real board's regulator still makes 3 V or more for its ESP32, and an Uno's chip runs from it.
BOARD_5V = (4.0, 5.25)
REGULATED_5V = (4.75, 5.25)
ESP_MODULE_VDD = (3.0, 3.6)
UNO_VIN = (7.0, 12.0)
NOMINAL_INPUT = {"VIN": 9.0, "5V": USB_VOLTS, "3V3": 3.3}
ATTINYS = ("attiny25", "attiny45", "attiny85")  # bare chips: no USB plug and no regulator
ATTINY_VCC = (2.7, 5.5)
MICROBITS = ("microbit", "microbit-breakout")
MICROBIT_3V = (1.8, 3.6)
# What a board's USB plug can deliver for as long as it takes. The micro:bit's USB chip makes its 3.3 V and gives no more.
USB_AMPS = {"uno": .5, **dict.fromkeys(ATTINYS, 0.0), **dict.fromkeys(MICROBITS, .120)}
BOARD_AMPS = {"uno": .050, "esp32": .055, "esp32-devkit-v4": .055, "esp32s3": .055, "esp32c3": .035, "esp32-cam": .080, "esp32s3-xiao-sense": .055,
              **dict.fromkeys(ATTINYS, .005), **dict.fromkeys(MICROBITS, .020)}  # typical estimates. The Inspector can change them
SERVO_KINDS = ("servo", "servo-360")
KEEPS_RUNNING = .9  # estimate


def usb_amps(key):
    return USB_AMPS.get(key, ESP_USB_AMPS)


def input_limits(key):
    if key in ATTINYS:
        return {"5V": ATTINY_VCC}
    if key in MICROBITS:
        return {"3V3": MICROBIT_3V}
    return {"VIN": UNO_VIN, "5V": BOARD_5V} if key == "uno" else {"5V": BOARD_5V, "3V3": ESP_MODULE_VDD}


def input_label(key, pin):
    if pin == "5V":
        return "VCC" if key in ATTINYS else "VIN" if key in ("esp32", "esp32s3") else "5V"
    return "3V" if pin == "3V3" and key in MICROBITS else pin


def logic_high(key, state):
    """How high the pins of a board with its own processor drive while it runs from this supply."""
    if key in ATTINYS or key in MICROBITS and state.source == "3V3":
        return state.volts
    if key in MICROBITS:
        return 3.3
    return min(USB_VOLTS, state.volts) if state.source == "5V" else USB_VOLTS


@dataclass(frozen=True)
class BoardPower:
    source: str = ""
    volts: float = 0.0
    issue: str = ""
    supply_id: str | None = None
    excess: float = 0.0  # the rated maximum, while the input is above it
    brownout: bool = False  # the board is held in reset, while its supply still reaches the rails
    shorted: str = ""  # the supply pin that is wired straight to GND, which leaves the board without power
    held: bool = False  # a supply is right on the 3.3 V pin of a board that runs from USB, so its regulator rests

    @property
    def ready(self):
        return bool(self.source) and not self.issue

    def describe(self, key):
        if self.excess:
            return (f"{input_label(key, self.source)} · {self.volts:g} V. "
                    f"This is above the {self.excess:g} V rating and can break the board.")
        if self.ready:
            limit = f", up to {usb_amps(key):g} A" if self.source == "USB" else ""
            return f"{input_label(key, self.source)} · {self.volts:g} V{limit}"
        if self.issue:
            return self.issue
        options = " or ".join(f"{low:g}–{high:g} V at {input_label(key, pin)}"
                              for pin, (low, high) in input_limits(key).items())
        return f"{'Wire' if key in ATTINYS else 'Use USB or wire'} {options} and GND."

    def short_alert(self, key):
        label = input_label(key, self.shorted)
        return (f"Short circuit · {label} to GND",
                f"{label} is wired straight to GND, so the USB power is cut and the board is off.", False)

    def outputs(self):
        if self.shorted:
            return {self.shorted: RAIL_VOLTS[self.shorted]}
        if not (self.ready or self.brownout):
            return {}
        if self.source in ("VIN", "USB"):
            return {"5V": USB_VOLTS} if self.held else {"5V": USB_VOLTS, "3V3": 3.3}
        return {"3V3": 3.3} if self.source == "5V" else {}


def resolve_power(boards, usb_boards, hub, dc_supplies, *, use_setpoints=False, running=()):
    """Start from USB and enabled supplies, so an unpowered rail cannot sustain itself.

    ``running`` are the boards that have power now. A supply behind other parts gives a little less once a board draws
    from it, so such a board only stops well below the voltage that it needs to start.
    """
    supplies = defaultdict(lambda: defaultdict(set))
    wired_supplies = defaultdict(list)
    for part in dc_supplies.values():
        pos = hub.term_net.get((part.id, "V+"))
        ground = hub.term_net.get((part.id, "GND"))
        if pos is not None and ground is not None:
            pair = pos, ground
            wired_supplies[pair].append(part)
            if part.is_on:
                volts = part.setpoint if use_setpoints else part.output_voltage
                supplies[pair][volts].add(part.id)

    def net(uid, pin):
        return hub.term_net.get((MCU, board_pin(uid, pin)))

    behind = {}  # the nets that get their voltage through other parts, such as a rectifier or a regulator
    for ends, volts in hub.fed.items():
        pair = tuple(hub.term_net[end] for end in ends)
        if pair not in supplies and volts > 0:
            behind[pair] = volts
            supplies[pair][volts].add(None)

    def inspect(uid, key, *, usb=False):
        ground = net(uid, "GND")
        if usb and ground is not None:
            # The Uno runs on 5 V, so a shorted 3.3 V output only loses that rail.
            for pin in ("5V",) if key == "uno" else ("5V", "3V3"):
                if net(uid, pin) == ground:
                    return BoardPower("USB", issue=f"{input_label(key, pin)} is wired straight to GND.", shorted=pin)
        inputs, benches = {}, 0
        excess = None
        disabled_supply = weak = None
        for pin, (low, high) in input_limits(key).items():
            positive = net(uid, pin)
            values = supplies.get((positive, ground), {})
            wired = wired_supplies.get((positive, ground), ())
            label = input_label(key, pin)
            if not values:
                if len(wired) == 1 and positive != ground and not wired[0].is_on:
                    disabled_supply = BoardPower(issue=f"The DC supply wired to {label} is off.")
                elif not hub.live and hub.behind_supply(board_pin(uid, pin), board_pin(uid, "GND")):
                    disabled_supply = BoardPower(issue=f"{label} gets its power through other parts. Press Play to see the voltage.")
                continue
            if positive == ground or len(values) > 1:
                return BoardPower(issue=f"Conflicting supplies at {label}.")
            (volts, sources), = values.items()
            if volts > high:
                # The board keeps running on an excessive input until the stress model breaks it.
                supply_id = next(iter(sources)) if len(sources) == 1 else None
                if excess is None or volts / high > excess.volts / excess.excess:
                    excess = BoardPower(pin, volts, supply_id=supply_id, excess=high)
                continue
            fed = (positive, ground) in behind
            if volts < (KEEPS_RUNNING * low if fed and uid in running and not usb else low):
                issue = f"{label} {'gets only' if fed else 'reads'} {volts:g} V and needs {low:g}–{high:g} V."
                supply_id = next(iter(sources)) if len(sources) == 1 else None
                low_power = None
                if len(wired) == 1 and wired[0].output_voltage == volts:
                    supply = wired[0]
                    if volts < low and low <= supply.setpoint <= high and supply.mode in ("CC", "CP"):
                        field = "current" if supply.mode == "CC" else "power"
                        low_power = BoardPower(issue=f"{issue} The DC supply is at its {field} limit.")
                if low_power is None:
                    if pin == "VIN" and REGULATED_5V[0] <= volts <= REGULATED_5V[1]:
                        issue += " For a regulated 5 V supply, move the lead to 5V."
                    low_power = BoardPower(pin, volts, issue, supply_id)
                if pin != "VIN" and not fed:
                    return low_power
                weak = weak or low_power  # it harms nothing, so whatever else is there runs the board
                continue
            inputs[pin] = volts, next(iter(sources)) if len(sources) == 1 else None
            benches += any(part.is_on for part in wired)
        if excess is not None:
            return excess
        if benches > 1:
            return BoardPower(issue="Use one power source at a time.")
        if usb and "3V3" in inputs and len(inputs) == 1:  # only USB gives the 5 V, and the pin drives itself unless a supply is right on it
            return BoardPower("USB", USB_VOLTS, held=(net(uid, "3V3"), ground) not in behind)
        if inputs:  # also beside USB, whose diode or switch lets the supply carry the board, and beside another board's rail
            source, (volts, supply_id) = next(iter(inputs.items()))
            return BoardPower(source, volts, supply_id=supply_id)
        return BoardPower("USB", USB_VOLTS) if usb else weak or disabled_supply or BoardPower()

    def publish(uid, state):
        ground = net(uid, "GND")
        if ground is None:
            return
        for pin, volts in state.outputs().items():
            if (positive := net(uid, pin)) is not None:
                if behind.pop((positive, ground), None) is not None:
                    del supplies[positive, ground]  # the rail holds this net now, and not what was measured there
                supplies[positive, ground][volts].add(state.supply_id)

    power = {uid: inspect(uid, key, usb=True) for uid, key in boards.items() if uid in usb_boards}
    for uid, state in power.items():
        publish(uid, state)
    pending = {uid: key for uid, key in boards.items() if uid not in power}
    while pending:
        results = {uid: inspect(uid, key) for uid, key in pending.items()}
        ready = {uid: state for uid, state in results.items() if state.ready}
        if not ready:
            power.update(results)
            break
        for uid, state in ready.items():
            power[uid] = state
            publish(uid, state)
            del pending[uid]
    return power, supplies


def supply_loads(boards, usb_boards, hub, dc_supplies, parts, board_draw):
    # Solve the requested feed first so a current limit can hold a board in brownout.
    power, rails = resolve_power(boards, usb_boards, hub, dc_supplies, use_setpoints=True)
    amps = defaultdict(float)
    reference = {}
    nets = hub.term_net
    for uid, state in power.items():
        if state.supply_id is None:
            continue
        amps[state.supply_id] += board_draw(uid)
        if nets.get((MCU, board_pin(uid, state.source))) == nets.get((state.supply_id, "V+")):
            reference[state.supply_id] = NOMINAL_INPUT[state.source]
    for part in parts:
        if part.broken:
            continue
        pair = nets.get((part.id, "VCC")), nets.get((part.id, "GND"))
        sources = rails.get(pair, {})
        if len(sources) == 1 and pair[0] != pair[1]:
            (volts, owners), = sources.items()
            if volts > 0 and len(owners) == 1:
                owner, = owners
                if owner is not None:
                    amps[owner] += part.load_amps(volts)
                    if pair[0] == nets.get((owner, "V+")):
                        reference.setdefault(owner, volts)

    # shortcut: board, servo and module currents as equivalent loads at the set voltage, use device models for exact curves.
    return {uid: current / reference.get(uid, USB_VOLTS) for uid, current in amps.items()}
