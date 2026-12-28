"""The Inspector cards of the parts that boards reach by radio: the WiFi router and the Bluetooth phone."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from gui import theme
from sim.bluetooth import INDICATE, NOTIFY, READ, WRITE, WRITE_FAST, uuid_name
from sim.lan import ASKING, CLOSED, OPEN


def open_board_page(air, uid) -> None:
    """Open what the board's web server shows in this computer's browser: at its own address where the network reaches it."""
    if (status := air.status.get(uid)) is None or not status.page:
        return
    if status.address in air.gate.ready:
        QDesktopServices.openUrl(QUrl(page_address(status)))
    else:
        QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{air.door(uid, status.page)}/"))


def page_address(status) -> str:
    """The address of a board's page, as somebody in its network types it."""
    return f"http://{status.address}" + (f":{status.page}/" if status.page != 80 else "/")


def value_text(value: bytes | None) -> str:
    """A value as text where it is text, and as numbers otherwise."""
    if value is None:
        return ""
    if value and all(32 <= byte < 127 for byte in value):
        return value.decode("ascii")
    return value.hex(" ").upper() or "empty"


def typed_value(text: str) -> bytes:
    """What a person typed: text as it is, and numbers after 0x, such as 0x01 or 0x 01 FF."""
    if re.fullmatch(r"\s*0x[0-9a-fA-F\s]+", text):
        digits = re.sub(r"\s|0x", "", text, flags=re.IGNORECASE)
        return bytes.fromhex(digits if len(digits) % 2 == 0 else "0" + digits)
    return text.encode()


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if (widget := item.widget()) is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


class RouterCard(QWidget):
    """Whether boards can join the router, and which ones did."""

    def __init__(self, part, settings, title, parent=None):
        super().__init__(parent)
        self._part, self._title, self._shown = part, title, None
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setProperty("simRole", "muted")
        layout.addWidget(self.status)
        self._boards = QVBoxLayout()
        self._boards.setSpacing(4)
        layout.addLayout(self._boards)
        self.reach = QLabel()
        self.reach.setWordWrap(True)
        self.reach.setTextFormat(Qt.TextFormat.PlainText)
        self.reach.setProperty("simRole", "muted")
        layout.addWidget(self.reach)
        self.let_in = QPushButton()
        self.let_in.setProperty("look", "quiet")
        self.let_in.clicked.connect(lambda: part.let_in(part.air.gate.state == CLOSED))
        layout.addWidget(self.let_in)
        self.settings = QPushButton("Network settings…")
        self.settings.setProperty("look", "quiet")
        self.settings.setProperty("circuitEdit", True)
        self.settings.clicked.connect(settings)
        layout.addWidget(self.settings)

    def refresh(self) -> None:
        part, boards = self._part, self._part.boards()
        lan, gate = part.lan if part.router() else None, part.air.gate if part.air is not None else None
        shown = dict(part.props), lan, gate and (gate.state, gate.problem, gate.ready), {uid: (one.address, one.page) for uid, one in boards.items()}
        if shown == self._shown:
            return
        self._shown = shown
        props = part.props
        self.status.setText(
            "Switched off" if not props["on"] else part.problem or
            f"{props['ssid']} · channel {props['channel']} · {props['signal']} dBm\n"
            + (f"Password {props['password']}" if props["password"] else "Open, without a password")
            + (f"\nIn your own network, {lan.network}\nRouter {lan.gateway}" if lan else
               "\nThis computer has no network now, so it has one of its own" if props["same_network"] else
               f"\nA network of its own, router {props['address'].strip()}")
            + ("" if props["internet"] else "\nNo Internet: the cable is out") + ("" if boards else "\nNo board has joined"))
        self.let_in.setVisible(bool(lan and gate))
        self.reach.setVisible(bool(lan and gate))
        if lan and gate:
            self.let_in.setText("Stop letting other devices in" if gate.state == OPEN else
                                "Waiting for your permission…" if gate.state == ASKING else "Let other devices in…")
            self.let_in.setEnabled(gate.state != ASKING)
            self.let_in.setToolTip("" if gate.state == OPEN else "Your computer asks for the administrator’s permission, because "
                                   "it answers for the boards’ addresses until you stop it or close the Simulator")
            self.reach.setText("\n".join(filter(None, (
                "Phones and computers in your network can open the boards’ addresses." if gate.state == OPEN else
                "Only this Simulator reaches the boards. A phone cannot.", gate.problem))))
        _clear(self._boards)
        for uid, one in boards.items():
            row = QWidget(self)
            theme.no_background(row)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            name = QLabel(f"{self._title(uid)}\n{one.address or 'Waiting for an address'}")
            name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            line.addWidget(name, 1)
            if one.page:
                page = QPushButton("Open page")
                page.setProperty("look", "quiet")
                page.setToolTip("Open the web page of this board in your browser")
                page.clicked.connect(lambda _on=False, uid=uid: open_board_page(part.air, uid))
                line.addWidget(page)
            self._boards.addWidget(row)


class PhoneCard(QWidget):
    """A Bluetooth app: every device around, and the values of the one it is connected to."""

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self._part, self._shown, self._layout, self._fields = part, None, None, {}
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setProperty("simRole", "muted")
        self.button = QPushButton()
        self.button.clicked.connect(lambda: self._part.ask("hang_up"))
        layout.addWidget(self.button)
        layout.addWidget(self.status)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        layout.addLayout(self._rows)
        self.refresh()

    def refresh(self) -> None:
        view, nearby = self._part.view, self._part.nearby()
        if (view, nearby) == self._shown:
            return
        self._shown = view, nearby
        self.button.setText("Cancel" if view.state == "connecting" else "Disconnect")
        self.button.setVisible(view.state != "scanning")
        self.status.setText(view.message or {
            "scanning": "Choose a device to connect to it." if view.found else
            "You can choose a board here while its sketch waits for a connection." if nearby else
            "No Bluetooth around. Add an ESP32 board.",
            "connecting": f"Connecting to {view.device}…"}.get(view.state, f"Connected to {view.device}"))
        layout = tuple(one.handle for one in view.characteristics) if view.state == "connected" else nearby
        if layout != self._layout:
            self._layout = layout
            _clear(self._rows)
            self._fields = {}
            if view.state == "connected":
                self._show_values(view)
            else:
                self._show_devices(nearby)
        for one in view.characteristics:
            if one.handle in self._fields:
                value, listen = self._fields[one.handle]
                value.setText(value_text(one.value) or "–")
                if listen is not None:
                    listen.setChecked(one.listening)

    def _show_devices(self, nearby) -> None:
        for name, detail, address in nearby:
            button = QPushButton("\n".join(filter(None, (name, detail, address))))
            button.setEnabled(bool(address))
            button.setToolTip("Connect to this device" if address else "This board does not wait for a connection now")
            button.clicked.connect(lambda _on=False, address=address: self._part.ask("open", address))
            self._rows.addWidget(button)

    def _show_values(self, view) -> None:
        service = None
        for one in view.characteristics:
            if one.service != service:
                service = one.service
                head = QLabel(uuid_name(service) or f"Service {service}")
                head.setProperty("simRole", "section")
                head.setWordWrap(True)
                head.setToolTip(service)
                self._rows.addWidget(head)
            box = QWidget(self)
            theme.no_background(box)
            lines = QVBoxLayout(box)
            lines.setContentsMargins(0, 0, 0, 0)
            lines.setSpacing(4)
            name = QLabel(uuid_name(one.uuid) or one.uuid)
            name.setProperty("simRole", "muted")
            name.setWordWrap(True)
            name.setToolTip(one.uuid)
            lines.addWidget(name)
            line = QHBoxLayout()
            value = QLabel("–")
            value.setMinimumWidth(1)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            line.addWidget(value, 1)
            listen = None
            if one.can & READ:
                read = QPushButton("Read")
                read.clicked.connect(lambda _on=False, handle=one.handle: self._part.ask("read", handle))
                line.addWidget(read)
            if one.can & (NOTIFY | INDICATE) and one.switch:
                listen = QPushButton("Listen")
                listen.setCheckable(True)
                listen.setToolTip("Show each value that the board sends by itself")
                listen.clicked.connect(lambda on, handle=one.handle: self._part.ask("listen_to", handle, on))
                line.addWidget(listen)
            lines.addLayout(line)
            if one.can & (WRITE | WRITE_FAST):
                line = QHBoxLayout()
                edit = QLineEdit()
                edit.setPlaceholderText("Text, or 0x01")
                edit.setAccessibleName(f"New value for {name.text()}")
                send = QPushButton("Write")

                def write(_on=False, handle=one.handle, edit=edit):
                    self._part.ask("write", handle, typed_value(edit.text()))
                send.clicked.connect(write)
                edit.returnPressed.connect(write)
                line.addWidget(edit, 1)
                line.addWidget(send)
                lines.addLayout(line)
            self._rows.addWidget(box)
            self._fields[one.handle] = value, listen
