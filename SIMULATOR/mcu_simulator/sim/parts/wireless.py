"""Parts that the boards reach by radio, without a wire. sim/esp_link.py is the radio itself."""

from __future__ import annotations

import ipaddress

from sim import lan
from sim.bluetooth import PhoneView
from sim.esp_link import Router

from .base import CATALOG, Part, PropDef


class _WirelessPart(Part):
    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None

    def on_attached(self, engine):
        self._engine = engine

    @property
    def air(self):
        return getattr(self._engine, "air", None)


class WifiRouterPart(_WirelessPart):
    """A WiFi network with addresses and names, and with the Internet of this computer behind it."""
    KIND = "wifi-router"
    LABEL = "WiFi router"
    SIZE = (150, 120)
    on = PropDef("bool", True, "Switched on")
    ssid = PropDef("str", "Simulator", "Network name (SSID)")
    password = PropDef("str", "12345678", "Password, empty for an open network")
    channel = PropDef("int", 6, "Channel", minimum=1, maximum=13)
    signal = PropDef("int", -50, "Signal at the boards in dBm", minimum=-95, maximum=-20)
    internet = PropDef("bool", True, "Connected to the Internet")
    same_network = PropDef("bool", True, "Same network as this computer")
    address = PropDef("str", "10.10.0.1", "Address of the router in a network of its own")

    @property
    def problem(self) -> str:
        """Why no board can use this router, or nothing."""
        if not 1 <= len(self.props["ssid"].encode()) <= 32:
            return "The network name needs 1 to 32 characters."
        if self.props["password"] and not 8 <= len(self.props["password"].encode()) <= 63:
            return "The password needs 8 to 63 characters, or none for an open network."
        try:
            address = ipaddress.IPv4Address(self.props["address"].strip())
        except ValueError:
            return "The address needs four numbers, such as 10.10.0.1."
        if not address.is_private or address.is_loopback or address.is_link_local or not 0 < address.packed[3] < 255:
            return "The address must be one for a home network, such as 10.10.0.1 or 192.168.1.1."
        return ""

    def router(self) -> Router | None:
        """What the boards see of it, or None while it is off."""
        if not self.props["on"] or self.problem:
            return None
        lan = self.lan
        return Router(self.id, self.props["ssid"], self.props["password"], int(self.props["channel"]),
                      int(self.props["signal"]), bool(self.props["internet"]), lan.gateway if lan else self.props["address"].strip(),
                      lan=lan)

    @property
    def lan(self):
        """The real network that the boards join, or None while the router has one of its own."""
        return lan.current() if self.props["same_network"] else None

    def let_in(self, wanted: bool) -> None:
        """Let the other devices of the real network reach the boards, or stop it. The system asks the person for the rights."""
        if self.air is not None and wanted and (network := self.lan):
            self.air.gate.open(network)
        elif self.air is not None and not wanted:
            self.air.gate.close()

    def boards(self) -> dict:
        """The boards in this network, with what each one does: {board: Status}."""
        status = self.air.status if self.air is not None else {}
        return {uid: one for uid, one in status.items() if one.router == self.id}

    def state(self):
        return {"on": self.router() is not None, "ssid": self.props["ssid"], "internet": self.props["internet"],
                "boards": len(self.boards())}


class BlePhonePart(_WirelessPart):
    """A phone with a Bluetooth app that finds the boards, connects, and reads and writes their values."""
    KIND = "ble-phone"
    LABEL = "Bluetooth phone"
    SIZE = (180, 340)

    @property
    def phone(self):
        return self.air.phones.get(self.id) if self.air is not None else None

    @property
    def view(self) -> PhoneView:
        return self.phone.view if self.phone is not None else PhoneView()

    def ask(self, action: str, *arguments) -> None:
        """Let the phone do something: open, hang_up, read, write or listen_to."""
        if (phone := self.phone) is not None:
            self.air.loop.call(getattr(phone, action), *arguments)

    def nearby(self) -> tuple:
        """Every Bluetooth device of the circuit as (name, detail, address). The address is empty for a board that
        nobody can connect to now, and the detail says what it does instead."""
        if self.air is None:
            return ()
        boards, status = self.air.boards, self.air.status
        devices, silent = [], dict(boards)
        for address, name, signal, uid in self.view.found:
            silent.pop(uid, None)
            title = boards.get(uid, "")
            linked = self._connection(status.get(uid)) or f"{signal} dBm"
            devices.append((name or title or "Unnamed device", " · ".join(filter(None, (title if name else "", linked))), address))
        return (*devices, *((title, self._connection(one := status.get(uid)) or (
            "Bluetooth is off" if one is None or not one.bluetooth else
            "Searching for a device" if one.searching else "On, not connected"), "") for uid, title in silent.items()))

    def _connection(self, status) -> str:
        """Which boards and phones a board is connected to, or nothing."""
        names = [self.air.boards.get(uid, "this phone" if uid == self.id else "a phone") for uid in status.peers] if status else ()
        return f"Connected to {', '.join(names)}" if names else ""

    def state(self):
        return {"view": self.view, "nearby": self.nearby()}


WIRELESS = WifiRouterPart, BlePhonePart
CATALOG.update({part.KIND: part for part in WIRELESS})
