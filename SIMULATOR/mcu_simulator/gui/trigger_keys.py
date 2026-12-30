"""Keys of the keyboard that work the buttons and switches on the map while the circuit runs.

A person gives each of them a key in the part's card. Its item keeps it in `trigger_keys`, by the names of its `controls()`."""

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolButton, QToolTip, QVBoxLayout,
                               QWidget)

from gui import theme
from gui.canvas_items import BoardItem
from main.qt.icons import icon

NAMED = {
    Qt.Key.Key_Space: "Space", Qt.Key.Key_Return: "Enter", Qt.Key.Key_Enter: "Enter",
    Qt.Key.Key_Left: "Left", Qt.Key.Key_Right: "Right", Qt.Key.Key_Up: "Up", Qt.Key.Key_Down: "Down",
    Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home", Qt.Key.Key_End: "End",
    Qt.Key.Key_PageUp: "PgUp", Qt.Key.Key_PageDown: "PgDn",
    **{Qt.Key(Qt.Key.Key_F1 + number - 1): f"F{number}" for number in range(1, 13) if number not in range(5, 10)},  # those run the circuit
}
FORMER = "F6", "F7", "F8", "F9"  # a project could give them to a button before they ran the circuit. It opens without them
COMMANDS = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
HELP = "This key works it while the simulation runs, unless you are typing somewhere"
FEW = 6  # fields that a card shows at once


def key_from(text: str) -> str:
    """The usual name of a key that somebody wrote, such as Q for q, or nothing for one that cannot be used."""
    if len(text) == 1:
        return text.upper() if text.isprintable() and not text.isspace() and len(text.upper()) == 1 else ""
    return next((name for name in NAMED.values() if name.casefold() == text.casefold()), "")


def key_name(event) -> str:
    """The name of the key of an event. Q is the same with and without Shift."""
    key = event.key()
    return NAMED.get(key) or (key_from(chr(key)) if 0x20 < key < 0x01000000 else "")


class TriggerKeys(QObject):
    """Listens to the keyboard of one window. It sees each key before the window's fields and buttons do."""

    def __init__(self, window):
        super().__init__(window)
        self.window, self._handle = window, None
        self._down = {}  # physical key: the control that it holds, or None for one that did its work already

    def watch(self) -> None:
        """Follow the window, which gets another handle when Qt has to make it anew."""
        handle = self.window.windowHandle()
        if handle is not None and handle is not self._handle:
            self._handle = handle
            handle.installEventFilter(self)

    # ── who has which key ────────────────────────────────────────────────────
    def item(self, uid):
        scene = self.window.scene
        return scene.boards.get(uid) or scene.part_items.get(uid)

    def owner(self, key):
        """The control that a key works, as (part or board, name)."""
        scene = self.window.scene
        return next(((uid, name) for items in (scene.boards, scene.part_items) for uid, item in items.items()
                     for name, own in item.trigger_keys.items() if own == key), None)

    def key(self, uid, name) -> str:
        item = self.item(uid)
        return item.trigger_keys.get(name, "") if item is not None else ""

    def title(self, uid, name) -> str:
        """What a person calls a control, with the name that the part has in the Inspector."""
        item = self.item(uid)
        words = item.controls()[name]
        return (item.title if isinstance(item, BoardItem) else f"{item.part.LABEL} · {uid}") + (f", {words}" if words else "")

    def give(self, uid, name, key) -> None:
        """Let a key work this control and no other one. Without a key it has none."""
        self.let_go()
        if key and (other := self.owner(key)) is not None:
            del self.item(other[0]).trigger_keys[other[1]]
        keys = self.item(uid).trigger_keys
        keys.pop(name, None)
        if key:
            keys[name] = key
        self.window._history_timer.start(0)
        self.window._refresh_live()

    def choose(self, uid, name, key) -> None:
        """Somebody picks a key for a control. One that works another control only moves when they say so."""
        if self.item(uid) is None or key == self.key(uid, name):
            return
        other = self.owner(key) if key else None
        if other is None or self._may_move(key, self.title(*other), self.title(uid, name)):
            self.give(uid, name, key)

    def _may_move(self, key, owner, here) -> bool:
        box = QMessageBox(QMessageBox.Icon.Warning, "Key already used", f"{key} already works {owner}.", parent=self.window)
        box.setInformativeText(f"Do you want to move it to {here}? The other one then has no key.")
        keep = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        move = box.addButton("Move the key", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        chosen = box.clickedButton()
        box.deleteLater()
        return chosen is move

    # ── the keyboard ─────────────────────────────────────────────────────────
    def eventFilter(self, _handle, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            code = event.nativeScanCode() or event.key()  # Shift may change its name before it comes up
            if event.isAutoRepeat():
                return code in self._down
            field = QApplication.focusWidget()
            if isinstance(field, KeyField) and field.waits:
                self._down[code] = None  # while it stays down, it is no shortcut of the map either
            elif (control := self._control(event, field)) is not None:
                self._down[code] = control
                self._work(control, True)
                return True
        elif kind == QEvent.Type.KeyRelease:
            code = event.nativeScanCode() or event.key()
            if event.isAutoRepeat():
                return code in self._down
            if (control := self._down.pop(code, None)) is not None:
                self._work(control, False)
                return True
        elif kind == QEvent.Type.FocusOut:  # nobody tells this window when the keys come up now
            self.let_go()
            self._down.clear()
        return False

    def _control(self, event, field):
        if (not self.window._circuit_on or self.window.scene.editable or event.modifiers() & COMMANDS or QApplication.activePopupWidget() is not None
                or self._typing(field)):
            return None
        return self.owner(key) if (key := key_name(event)) else None

    def _typing(self, field) -> bool:
        """Whether the keys belong to what has the focus: something that takes text, a web page, the assistant, or the Schematic
        tab, where R turns a symbol."""
        if field is None:
            return False
        if field.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled):
            return True
        if any(page.isAncestorOf(field) for page in (self.window.assistant, self.window._schematic_tab)):
            return True
        while field is not None and not field.inherits("QWebEngineView"):
            field = field.parentWidget()
        return field is not None

    def let_go(self) -> None:
        """Let every button come up that a key holds. The keys count again when they are pressed anew."""
        for code, control in self._down.items():
            self._down[code] = None
            if control is not None:
                self._work(control, False)

    def _work(self, control, down) -> None:
        """Do what the mouse does there."""
        uid, name = control
        item, scene = self.item(uid), self.window.scene
        if item is None:
            return
        if not isinstance(item, BoardItem):
            if not (change := item.flip(name)):
                self.window._interact(uid, down, name)
            elif down:
                scene._set_values(item, change)
        elif name == "RESET":
            item.set_reset_pressed(down)
            scene.board_reset.emit(uid, down)
        else:
            scene.hold_board_button(item, name, down)

    def play(self) -> None:
        """The simulation starts. Whoever pressed Play in the toolbar wants the keys on the map and not on that button."""
        scene, field = self.window.scene, QApplication.focusWidget()
        if self.window._toolbar.isAncestorOf(field) and any(item.trigger_keys for item in (*scene.boards.values(), *scene.part_items.values())):
            self.window.view.setFocus()

    def fields(self, uid):
        """What the card of a part or board shows to choose its keys, or nothing without buttons and switches."""
        item = self.item(uid)
        return KeyFields(self, uid, item) if item is not None and item.controls() else None


class KeyField(QPushButton):
    """The key of one control. A click waits for the next key that somebody presses, and takes it."""

    chosen = Signal(str)  # another key, or nothing to take it away

    def __init__(self, name, narrow=False):
        super().__init__()
        self.waits, self._key, self._narrow = False, "", narrow
        self.setProperty("look", "quiet")
        self.setAccessibleName(name)
        self.setToolTip(f"{HELP}.\nClick it and press a key. Backspace takes the key away.")
        self.setMinimumWidth(34)
        self.clicked.connect(lambda: self._wait(not self.waits))
        self._show()

    def show_key(self, key) -> None:
        if key != self._key:
            self._key = key
            self._show()

    def _show(self) -> None:
        self.setText(("…" if self._narrow else "Press a key…") if self.waits else self._key or ("–" if self._narrow else "None"))

    def _wait(self, waits) -> None:
        self.waits = waits
        self._show()
        if waits:
            self.setFocus()

    def event(self, event) -> bool:
        if self.waits and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()  # so that a shortcut of the window, such as F5, arrives as a key
            return True
        if self.waits and event.type() == QEvent.Type.KeyPress:
            if not event.isAutoRepeat():
                self._take(event)
            return True
        return super().event(event)

    def _take(self, event) -> None:
        key = "" if event.modifiers() & COMMANDS else key_name(event)
        if key or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self._wait(False)
            QTimer.singleShot(0, self, lambda: self.chosen.emit(key))  # a question may follow, and this key is still on its way
        elif event.key() == Qt.Key.Key_Escape:
            self._wait(False)
        elif event.key() not in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta, Qt.Key.Key_CapsLock):
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height())), "The app needs this key itself. Press another one.", self)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self.waits:
            self._wait(False)


class KeyFields(QWidget):
    """The fields for all buttons and switches of one part or board. Many of them open with a button."""

    def __init__(self, keys: TriggerKeys, uid, item):
        super().__init__()
        theme.no_background(self)
        self._keys, self._uid, self._fields, self.item, self._clear, self._look = keys, uid, {}, item, None, None
        controls = item.controls()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        if len(controls) == 1:
            (name, words), = controls.items()
            row = QHBoxLayout()
            row.setSpacing(6)
            label = self._label(f"{words[0].upper()}{words[1:]} key" if words else "Trigger key")
            row.addWidget(label)
            row.addWidget(self._field(name, label.text()), 1)
            clear = self._clear = QToolButton()
            clear.setObjectName("sim-build-close")
            clear.setFixedSize(20, 20)
            policy = clear.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            clear.setSizePolicy(policy)
            clear.setToolTip("Take the key away")
            clear.setAccessibleName("Take the key away")
            clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            clear.clicked.connect(lambda: keys.choose(uid, name, ""))
            row.addWidget(clear)
            lay.addLayout(row)
        else:
            table = QWidget()
            theme.no_background(table)
            grid = QGridLayout(table)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(6)
            grid.setVerticalSpacing(5)
            across = item.KEYS_ACROSS
            for place, (name, words) in enumerate(controls.items()):
                line, column = divmod(place, across)
                grid.addWidget(self._label(words.split()[-1]), line, 2 * column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                grid.addWidget(self._field(name, f"Key for {words}", narrow=True), line, 2 * column + 1)
                grid.setColumnStretch(2 * column + 1, 1)
            if len(controls) > FEW:
                opener = QPushButton("Trigger keys…")
                opener.setProperty("look", "quiet")
                opener.setCheckable(True)
                opener.setToolTip(f"Choose a key of your keyboard for each. {HELP}.")
                opener.toggled.connect(table.setVisible)
                lay.addWidget(opener)
                table.hide()
            else:
                lay.addWidget(self._label("Trigger keys"))
            lay.addWidget(table)
        self.refresh()

    def _label(self, text) -> QLabel:
        label = QLabel(text)
        label.setProperty("simRole", "muted")
        return label

    def _field(self, name, words, narrow=False) -> KeyField:
        field = self._fields[name] = KeyField(words, narrow)
        field.chosen.connect(lambda key: self._chosen(name, key))
        return field

    def _chosen(self, name, key) -> None:
        self._keys.choose(self._uid, name, key)
        self._keys.window.view.setFocus()  # the keys work there at once

    def refresh(self) -> None:
        for name, field in self._fields.items():
            field.show_key(self.item.trigger_keys.get(name, ""))
        if self._clear is not None:
            if (has := bool(self.item.trigger_keys)) == self._clear.isHidden():
                self._clear.setVisible(has)
            if self._look != theme.Theme.active_theme:
                self._look = theme.Theme.active_theme
                self._clear.setIcon(icon("close", theme.muted_color(), size=12))
