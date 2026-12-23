"""Pin hub: wire nets between the MCU and part terminals.

A net joins MCU board pins and part terminals through wires. Each net resolves
one electrical story:

- digital level: strongest driver wins; conflicts read as indeterminate and
  raise a short flag (the GUI paints those wires hot). Pull-ups (MCU or part)
  drive undriven nets high; nothing at all reads floating.
- PWM: an MCU timer output on the net carries (duty, frequency) alongside the
  level, so LEDs can dim from analogWrite().
- analog: a part may declare a voltage (potentiometer wiper, LDR) that the ADC
  mux reads.

Subscribers (parts) are called on every relevant change with the simulation
time in cycles, which is what pulse-measuring parts (servo, DHT22, HC-SR04)
key off.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import chain

MCU = "mcu"
JUNCTION = "junction"
# Board supply outputs. Two different rails on one net fight like any short.
RAIL_VOLTS = {"5V": 5.0, "3V3": 3.3}
PULL_SIEMENS = 1 / 35_000  # a pin's internal pull-up or pull-down
INPUT_HIGH_VOLTS = 2.2  # an input above this reads HIGH


def _input_level(net) -> int:
    """What a digital read sees. An analog voltage counts too, and a floating pin reads low."""
    return int(net.analog is not None and net.analog > INPUT_HIGH_VOLTS) if net.level is None else int(bool(net.level))


def board_pin(board_id, pin):
    return pin if board_id == MCU else (board_id, pin)


def native_pin(key):
    return key[1] if isinstance(key, tuple) else key


def net_roots(connections):
    """Map each terminal in a set of direct connections to its electrical net."""
    parent = {}

    def find(terminal):
        parent.setdefault(terminal, terminal)
        while parent[terminal] != terminal:
            parent[terminal] = parent[parent[terminal]]
            terminal = parent[terminal]
        return terminal

    for a, b in connections:
        first, second = find(a), find(b)
        if first != second:
            parent[second] = first
    return {terminal: find(terminal) for terminal in parent}


class Net:
    __slots__ = ("nid", "members", "level", "pull_up", "pull_down", "shorted",
                 "pwm", "analog", "rail_voltage", "strength", "floating", "subs", "source", "passive")

    def __init__(self, nid: int):
        self.nid = nid
        self.members: set[tuple] = set()
        self.level: int | None = None
        self.pull_up = False
        self.pull_down = False
        self.shorted = False
        self.pwm: tuple[float, float] | None = None  # (duty, freq)
        self.analog: float | None = None
        self.rail_voltage: float | None = None
        self.strength = 1.0  # how much of its usual LED current a sagging board still drives
        self.floating = True
        self.subs: list = []
        self.source: float | None = None  # the voltage something drives here directly
        self.passive = False  # its level only arrives through resistors


_NET_STATE = tuple(name for name in Net.__slots__ if name not in ("nid", "members", "subs"))


class PinHub:
    def __init__(self, board_pins: dict, header_modes: dict[str, str] | None = None):
        self.nets: dict[int, Net] = {}
        self.term_net: dict[tuple, int] = {}  # terminal -> net id
        self.mcu: dict[int | str, dict] = {}
        self.live = True  # while False nothing in the circuit has power, so every net floats
        self.wire_style_revision = 0
        self._next_nid = 1
        self.on_mcu_input = None  # callback(pin_num, level_bool) — engine wires
        self.on_net_changed = None  # callback(net) — engine notifies GUI
        self.on_load_changed = None
        self._parts: dict[str, object] = {}
        self.wired = frozenset()  # the terminals that have a wire
        self.logic_volts = {}  # board: how high its pins drive, 5 V unless named here
        self._part_terminals: dict[str, dict] = {}  # part_id -> {pin_name: role dict}
        self._resistor_paths = {}
        self._resistive = {}
        self._output_nets = set()
        self._settling_outputs = False
        modes = dict.fromkeys(board_pins, "in")
        modes.update(header_modes or {})
        self.configure_pins(modes)

    def configure_pins(self, modes, retained=()):
        self.mcu = {key: self.mcu[key] if key in retained and key in self.mcu else
                    {"mode": mode, "level": int(native_pin(key) in RAIL_VOLTS), "pull": mode == "pullup",
                     "duty": None, "freq": None, "pwm_value": None} for key, mode in modes.items()}
    # ── topology ─────────────────────────────────────────────────────────────
    def register_part(self, part) -> None:
        self._parts[part.id] = part
        self._part_terminals[part.id] = part.terminals()

    def unregister_part(self, part_id: str) -> None:
        self._parts.pop(part_id, None)
        self._part_terminals.pop(part_id, None)

    def rebuild(self, wires: list[tuple], *, keep: bool = False) -> None:
        """Rebuild nets from wire list [(part_a, pin_a, part_b, pin_b)].

        Endpoints are MCU pins, part terminals or passive (JUNCTION, id) nodes.
        Unconnected terminals get singleton nets so parts still resolve their state.
        ``keep`` carries the levels over, for a running circuit in which only a button opened or closed.
        """
        before = {end: self.nets[nid] for end, nid in self.term_net.items()} if keep else {}
        self.wire_style_revision += 1
        endpoints = {end for wire in wires for end in wire}
        self.wired = frozenset(endpoints)
        # MCU pins always exist as terminals
        for key in self.mcu:
            endpoints.add((MCU, key))
        # part terminals exist even unwired
        for pid, terms in self._part_terminals.items():
            for name in terms:
                endpoints.add((pid, name))
        links = (((pid, a), (pid, b)) for pid, part in self._parts.items() for a, b in part.internal_connections())
        roots = net_roots(chain(wires, links))
        nets: dict[tuple, int] = {}
        self.nets.clear()
        self.term_net.clear()
        self._resistor_paths.clear()
        for ep in endpoints:
            root = roots.get(ep, ep)
            if root not in nets:
                nets[root] = self._next_nid
                self.nets[self._next_nid] = Net(self._next_nid)
                self._next_nid += 1
            self.term_net[ep] = nets[root]
            self.nets[nets[root]].members.add(ep)
        joined = []  # terminals that just met a net that was already driven
        for net in self.nets.values() if keep else ():
            earlier = {id(old): old for end in net.members if (old := before.get(end)) is not None}
            if earlier:
                carried = next((old for old in earlier.values() if old.source is not None), next(iter(earlier.values())))
                for name in _NET_STATE:
                    setattr(net, name, getattr(carried, name))
                joined += (end for end in net.members if before.get(end) not in (carried, None))
        # register subscriptions
        for pid, part in self._parts.items():
            terms = self._part_terminals.get(pid, {})
            for name in terms:
                net = self.nets[self.term_net[(pid, name)]]
                net.subs.append((pid, name))
        self._resistive = defaultdict(list)  # net id: the nets behind its resistors
        for pid, part in self._parts.items():
            if part.KIND == "resistor" and not part.broken:
                a, b = self.term_net[(pid, "1")], self.term_net[(pid, "2")]
                if a != b:
                    self._resistive[a].append((self.nets[b], part))
                    self._resistive[b].append((self.nets[a], part))
        for part in self._parts.values():
            if hasattr(part, "on_rewire"):
                part.on_rewire()
        self.recompute_all()
        for end in joined:
            self._tell(end, self.nets[self.term_net[end]], self._now())

    def resistor_path(self, terminal: tuple) -> list[tuple[Net, tuple]]:
        """Find reachable nets and the series resistors used to reach them."""
        if terminal in self._resistor_paths:
            return self._resistor_paths[terminal]
        root = self.term_net[terminal]
        visited = {root}
        path = [(self.nets[root], ())]
        # shortcut: one path per net; use a circuit solver for parallel networks.
        for net, resistors in path:
            for pid, pin in net.members:
                part = self._parts.get(pid)
                if part is not None and part.KIND == "resistor" and not part.broken:
                    opposite = (pid, "2" if pin == "1" else "1")
                    nid = self.term_net[opposite]
                    if nid not in visited:
                        visited.add(nid)
                        path.append((self.nets[nid], (*resistors, part)))
        self._resistor_paths[terminal] = path
        return path

    def resistance_changed(self, part_id: str) -> None:
        nid = self.term_net.get((part_id, "1"))
        if nid is None:
            return
        net = self.nets[nid]
        cycles = self._now()
        for pid, pin in net.subs:
            part = self._parts.get(pid)
            if part is not None and part.KIND in ("led", "rgbled"):
                part.on_net(pin, net, cycles)
        for pin in "12":
            self.recompute(self.nets[self.term_net[(part_id, pin)]])
        self.load_changed()

    def load_changed(self):
        if self.on_load_changed is not None:
            self.on_load_changed()

    # ── MCU side ─────────────────────────────────────────────────────────────
    def mcu_update(self, pin_num: int, **fields) -> None:
        st = self.mcu.get(pin_num)
        if st is None:
            return
        st.update(fields)
        self._recompute_pin_nets(pin_num)

    def _recompute_pin_nets(self, pin_num: int) -> None:
        nid = self.term_net.get((MCU, pin_num))
        if nid is not None:
            self.recompute(self.nets[nid])

    # ── part side ────────────────────────────────────────────────────────────
    def set_part_drive(self, part_id: str, pin_name: str, level: int | None) -> None:
        """A part drives its terminal strongly (0/1) or releases (None)."""
        part = self._parts.get(part_id)
        if part is None:
            return
        part._drive_level = level
        nid = self.term_net.get((part_id, pin_name))
        if nid is not None:
            self.recompute(self.nets[nid])

    def set_part_pull(self, part_id: str, pin_name: str, up: bool | None) -> None:
        part = self._parts.get(part_id)
        if part is None:
            return
        part._pull = up
        nid = self.term_net.get((part_id, pin_name))
        if nid is not None:
            self.recompute(self.nets[nid])

    def set_part_analog(self, part_id: str, pin_name: str, volts: float) -> None:
        part = self._parts.get(part_id)
        if part is None:
            return
        part._analog_volts = volts
        nid = self.term_net.get((part_id, pin_name))
        if nid is not None:
            self.recompute(self.nets[nid])

    def outputs_changed(self, part_id, pins):
        self._output_nets.update(nid for pin in pins if (nid := self.term_net.get((part_id, pin))) is not None)
        if self._settling_outputs:
            return
        self._settling_outputs = True
        try:
            # Bound zero-delay feedback loops in digital circuits.
            for _ in range(128):
                if not self._output_nets:
                    break
                pending, self._output_nets = self._output_nets, set()
                for nid in pending:
                    self.recompute(self.nets[nid])
        finally:
            self._output_nets.clear()
            self._settling_outputs = False

    def external_drive(self, part_id, pin):
        if not self.live:
            return None
        net = self.nets.get(self.term_net.get((part_id, pin)))
        levels = set()
        for kind, key in net.members if net else ():
            if kind == MCU:
                state = self.mcu[key]
                if state["mode"] == "out" and state["duty"] is None:
                    levels.add(state["level"])
            elif kind != part_id and (part := self._parts.get(kind)) is not None and not part.broken:
                level, _ = part.pin_drive(key)
                if level is not None:
                    levels.add(level)
        if not levels and net is not None and net.passive:
            return net.level
        return levels.pop() if len(levels) == 1 else None

    # ── resolution ───────────────────────────────────────────────────────────
    def recompute_all(self) -> None:
        for net in list(self.nets.values()):
            self.recompute(net)

    def recompute(self, net: Net) -> None:
        strong_hi = strong_lo = False
        pull_up = pull_down = False
        pwm = None
        analog = None
        strength = 1.0
        rail = None
        rails = set()
        for member in net.members if self.live else ():
            kind, key = member
            if kind == MCU:
                st = self.mcu.get(key)
                if st is None:
                    continue
                if st["mode"] == "out":
                    if (volts := st.get("rail_voltage", RAIL_VOLTS.get(native_pin(key)))) is not None and st["level"]:
                        rail = volts
                        rails.add(rail)
                    if st["level"] or st["duty"] is not None:
                        strength = st.get("strength", 1.0)
                    if st["duty"] is not None:
                        pwm = (st["duty"], st["freq"] or 0)
                    else:
                        if st["level"]:
                            strong_hi = True
                        else:
                            strong_lo = True
                else:
                    if st["mode"] == "pulldown":
                        pull_down = True
                    elif st["pull"]:
                        pull_up = True
            else:
                part = self._parts.get(kind)
                if part is None or part.broken:
                    continue
                role = self._part_terminals.get(kind, {}).get(key, {})
                drive, drive_voltage = part.pin_drive(key)
                pull = getattr(part, "_pull", None)
                volts = getattr(part, "_analog_volts", None)
                if role.get("kind") == "analog" and volts is not None:
                    analog = volts
                if drive is not None:
                    if drive and drive_voltage is not None:
                        if role.get("rail"):
                            rail = drive_voltage
                            rails.add(rail)
                        else:
                            analog = drive_voltage
                    if drive:
                        strong_hi = True
                    else:
                        strong_lo = True
                if pull is True:
                    pull_up = True
                elif pull is False:
                    pull_down = True
        shorted = (strong_hi and strong_lo) or len(rails) > 1
        rail_voltage = rail if not shorted and pwm is None else None
        if rail is not None and rail != 5.0 and analog is None and not shorted:
            analog = rail  # the ADC reads 3.3 V (about 675) from the 3.3V header
        if shorted:
            level = None
        elif strong_hi:
            level = 1
        elif strong_lo:
            level = 0
        elif pull_up:
            level = 1
        elif pull_down:
            level = 0
        else:
            level = None
        net.pull_up = pull_up
        net.pull_down = pull_down
        previous = net.source
        net.source = (None if shorted else rail_voltage if rail_voltage is not None else analog if analog is not None
                      else self._logic_volts(net) * (pwm[0] if pwm is not None else level)
                      if pwm is not None or strong_hi or strong_lo else None)
        behind = self._resistive.get(net.nid)
        if behind and net.source is None and not shorted:
            self._settle_resistors(net)
            return
        changed = self._apply(net, level, pwm, analog, rail_voltage, strength, shorted)
        if behind and (changed or previous != net.source):
            settled = set()
            for other, _ in behind:
                if other.source is None and not other.shorted and other.nid not in settled:
                    settled |= self._settle_resistors(other)

    def _apply(self, net, level, pwm, analog, rail_voltage=None, strength=1.0, shorted=False, passive=False) -> bool:
        if shorted != net.shorted:
            self.wire_style_revision += 1
        state = level, pwm, analog, rail_voltage, strength, shorted
        changed = state != (net.level, net.pwm, net.analog, net.rail_voltage, net.strength, net.shorted)
        net.level, net.pwm, net.analog, net.rail_voltage, net.strength, net.shorted = state
        net.passive = passive
        net.floating = level is None and pwm is None and not passive
        if changed:
            self._propagate(net)
        return changed

    def _logic_volts(self, net: Net) -> float:
        """How high a driven 1 is: the supply of the board that drives it, or 5 V from a part."""
        return max((self._board_volts(key) for kind, key in net.members
                    if kind == MCU and self.mcu[key]["mode"] == "out"), default=RAIL_VOLTS["5V"])

    def _board_volts(self, key) -> float:
        return self.logic_volts.get(key[0] if isinstance(key, tuple) else MCU, RAIL_VOLTS["5V"])

    def _settle_resistors(self, start: Net) -> set[int]:
        """Work out the voltages that reach undriven nets through resistors, such as a pull-up or a divider."""
        nodes, drivers = {start.nid: start}, {}
        for net in (queue := [start]):
            for other, _ in self._resistive[net.nid]:
                if other.source is None and not other.shorted:
                    if other.nid not in nodes:
                        nodes[other.nid] = other
                        queue.append(other)
                elif not other.shorted:
                    drivers[other.nid] = other
        links = {}
        for nid, net in nodes.items():
            fixed = [(PULL_SIEMENS, self._pull_volts(net))] if net.pull_up else [(PULL_SIEMENS, 0.0)] if net.pull_down else []
            loose = []
            for other, part in self._resistive[nid]:
                siemens = 1 / max(part.resistance, .001)
                if other.nid in nodes:
                    loose.append((siemens, other.nid))
                elif other.nid in drivers:
                    fixed.append((siemens, other.source))
            links[nid] = fixed, loose
        if not any(fixed for fixed, _ in links.values()):
            for net in nodes.values():
                self._apply(net, None, None, None)
            return set(nodes)
        volts = dict.fromkeys(nodes, 0.0)
        for _ in range(200 if len(nodes) > 1 else 1):
            moved = 0.0
            for nid, (fixed, loose) in links.items():
                total = sum(siemens for siemens, _ in chain(fixed, loose))
                value = (sum(siemens * source for siemens, source in fixed)
                         + sum(siemens * volts[other] for siemens, other in loose)) / total
                moved = max(moved, abs(value - volts[nid]))
                volts[nid] = value
            if moved < 1e-6:
                break
        only = next(iter(drivers.values())) if len(drivers) == 1 else None
        pwm, strength = (only.pwm, only.strength) if only is not None else (None, 1.0)
        for nid, net in nodes.items():
            level = only.level if pwm is not None else int(volts[nid] > INPUT_HIGH_VOLTS)
            self._apply(net, level, pwm, round(volts[nid], 6), strength=strength, passive=True)
        return set(nodes)

    def _pull_volts(self, net: Net) -> float:
        return max((self._board_volts(key) for kind, key in net.members if kind == MCU), default=RAIL_VOLTS["5V"])

    def _propagate(self, net: Net) -> None:
        cycles = self._now()
        for end in net.members:
            if end[0] == MCU:
                self._tell(end, net, cycles)
        for end in net.subs:
            self._tell(end, net, cycles)
        if self.on_net_changed is not None:
            self.on_net_changed(net)

    def _tell(self, end, net, cycles) -> None:
        """Let a board input or a part see what its net does now."""
        kind, key = end
        if kind == MCU:
            state = self.mcu.get(key)
            if state is not None and state["mode"] != "out" and self.on_mcu_input is not None:
                self.on_mcu_input(key, _input_level(net))
        elif (part := self._parts.get(kind)) is not None:
            try:
                part.on_net(key, net, cycles)
            except Exception:
                pass

    _now = lambda self: 0  # replaced by the engine

    # ── reads ────────────────────────────────────────────────────────────────
    def mcu_input_level(self, pin_num: int) -> int:
        nid = self.term_net.get((MCU, pin_num))
        if nid is None:
            return 0
        net = self.nets.get(nid)
        return 0 if net is None else _input_level(net)

    def mcu_input_floating(self, pin_num: int) -> bool:
        nid = self.term_net.get((MCU, pin_num))
        if nid is None:
            return True
        return self.nets[nid].floating

    def analog_volts(self, channel: int) -> float:
        """ADC channel 0..5 → board pin A0..A5."""
        return self.pin_voltage(14 + channel, logic_high=5.0)

    def pin_voltage(self, pin_num: int, *, logic_high: float) -> float:
        nid = self.term_net.get((MCU, pin_num))
        net = self.nets.get(nid)
        if net is None or net.shorted:
            return 0.0
        if net.rail_voltage is not None:
            return net.rail_voltage
        if net.analog is not None:
            return net.analog
        return logic_high if net.level == 1 else 0.0

    def supply_voltage(self, part_id: str, pin="VCC", *, implicit=True) -> float:
        if not self.live:
            return 0.0
        vcc = self.nets.get(self.term_net.get((part_id, pin)))
        ground = self.nets.get(self.term_net.get((part_id, "GND")))
        # Legacy signal-only projects use the virtual Uno supply.
        if vcc is None or ground is None or len(vcc.members) == len(ground.members) == 1:
            return RAIL_VOLTS["5V"] if implicit else 0.0
        if (ground.level == 0 and ground.pwm is None
                and any(native_pin(key) == "GND" if kind == MCU else
                        self._part_terminals.get(kind, {}).get(key, {}).get("ground", False)
                        for kind, key in ground.members)):
            return vcc.rail_voltage or 0.0
        return 0.0

    def is_shorted(self, pin_num: int) -> bool:
        nid = self.term_net.get((MCU, pin_num))
        return bool(nid and self.nets[nid].shorted)


class I2CBus:
    """Minimal I2C target bus: devices register by 7-bit address."""

    def __init__(self) -> None:
        self.devices: dict[int, object] = {}
        self.in_transaction = False
        self.current: object | None = None
        self.current_read = False

    def attach(self, address: int, device) -> None:
        self.devices[address & 0x7F] = device

    def detach(self, address: int) -> None:
        self.devices.pop(address & 0x7F, None)

    def start(self) -> None:
        self.in_transaction = True

    def restart(self) -> None:
        self.in_transaction = True

    def stop(self) -> None:
        if self.current is not None:
            try:
                self.current.i2c_stop()
            except Exception:
                pass
        self.current = None
        self.in_transaction = False

    def write_address(self, byte: int) -> bool:
        addr = byte >> 1
        self.current_read = bool(byte & 1)
        dev = self.devices.get(addr)
        if dev is None or not getattr(dev, "powered", True):
            self.current = None
            return False
        self.current = dev
        try:
            dev.i2c_start(read=self.current_read)
        except Exception:
            pass
        return True

    def write_byte(self, byte: int) -> bool:
        if self.current is None:
            return False
        try:
            return bool(self.current.i2c_write(byte))
        except Exception:
            return True

    def read_byte(self, ack: bool) -> tuple[int, bool]:
        if self.current is None:
            return 0xFF, False
        try:
            b, more = self.current.i2c_read(ack=ack)
            return b & 0xFF, bool(more)
        except Exception:
            return 0xFF, False
