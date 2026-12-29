"""Keypads: a grid of wires in which each key joins the one of its row with the one of its column."""

from __future__ import annotations

from .base import CATALOG
from .switches import ContactPart


class KeypadPart(ContactPart):
    """A membrane keypad. There are no diodes in it, so three keys held at the corners of a rectangle join the fourth
    corner as well, as on the real one."""
    KIND, LABEL = "keypad-4x4", "Membrane keypad 4x4"
    SIZE = (205, 310)
    KEYS = tuple("123A"), tuple("456B"), tuple("789C"), tuple("*0#D")  # row by row
    PINS = READINGS = "R1", "R2", "R3", "R4", "C1", "C2", "C3", "C4"  # as its plug has them, from left to right
    LIVE = "key",
    RATED_AMPS = .03

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.key, self.held = "", ()  # the one under the pointer, and those that stay down without a finger
        self.pressed = ()  # and those under other fingers, from the keyboard or an assistant

    @property
    def contacts(self) -> tuple:
        """The two pins that each key joins, and its name."""
        return tuple((f"R{row}", f"C{column}", key) for row, keys in enumerate(self.KEYS, 1) for column, key in enumerate(keys, 1))

    @property
    def down(self) -> tuple:
        return tuple(key for keys in self.KEYS for key in keys if key == self.key or key in self.pressed or key in self.held)

    def terminals(self):
        return {pin: {"kind": "digital", "label": f"{pin} ({'row' if pin[0] == 'R' else 'column'})"} for pin in self.PINS}

    def internal_connections(self):
        down = self.down
        return tuple((row, column) for row, column, key in self.contacts if key in down)

    def _move(self, key, held, pressed=None) -> None:
        before, self.key, self.held = self.down, key, held
        self.pressed = self.pressed if pressed is None else pressed
        if self._engine is not None and self.down != before:
            self._engine.contact_changed()

    def _works(self, key) -> bool:
        return self.live and any(key in keys for keys in self.KEYS)

    def set_key(self, key) -> None:
        """The pointer on a key, or on none. Pressing one that is held takes it over, so letting go releases it."""
        key = key if self._works(key) else ""
        self._move(key, tuple(other for other in self.held if other != key))

    def press(self, down: bool, key: str = "") -> None:
        """One more finger on a key, or off it. Any number of them can be down together. Without a name all of them go."""
        others = tuple(other for other in self.pressed if key and other != key)
        if down and self._works(key):
            self._move(self.key, tuple(other for other in self.held if other != key), (*others, key))
        else:
            self._move(self.key, self.held, others)

    def hold(self, held: bool, key: str = "") -> None:
        """Keep a key down without a finger on it, or let it come up. Without a name all of them come up."""
        others = tuple(other for other in self.held if key and other != key)
        self._move(self.key, (*others, key) if held and key and self.live else others)

    def on_clock_reset(self):
        self._move("", (), ())

    def strain(self, engine):
        for row, column, key in self.contacts:
            if key in self.down:
                yield "Overcurrent", f"Key {key}", abs(engine.measure().edge((self.id, row, column)).mean()) * 1000, self.RATED_AMPS * 1000, 2 * self.RATED_AMPS * 1000, "mA"

    def state(self):
        return {"down": self.down, "held": self.held}


class KeypadThreePart(KeypadPart):
    KIND, LABEL = "keypad-4x3", "Membrane keypad 4x3"
    SIZE = (160, 310)
    KEYS = tuple(keys[:3] for keys in KeypadPart.KEYS)
    PINS = READINGS = KeypadPart.PINS[:7]


class ButtonMatrixPart(KeypadPart):
    """Sixteen pushbuttons on a board, wired like a keypad."""
    KIND, LABEL = "button-matrix", "Button matrix 4x4"
    SIZE = (260, 215)
    KEYS = tuple(tuple(f"S{4 * row + column}" for column in range(1, 5)) for row in range(4))
    PINS = READINGS = "C4", "C3", "C2", "C1", "R1", "R2", "R3", "R4"  # from top to bottom
    RATED_AMPS = .05


KEYPADS = KeypadThreePart, KeypadPart, ButtonMatrixPart
CATALOG.update((part.KIND, part) for part in KEYPADS)
