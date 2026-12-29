"""The languages that a sketch can be written in, by the names that MCU Flasher has for them, and what each board takes."""

import re
from dataclasses import dataclass
from pathlib import Path

from main.core.project_scaffold import C_MAIN_TEMPLATE
from main.core.sketch_project import MICROPYTHON_STARTER
from sim.esp32 import ESP_BOARDS
from sim.power import MICROBITS

PYTHON_MAIN = "main.py"


@dataclass(frozen=True)
class Language:
    label: str
    main: str  # the main file: its extension, or for MicroPython its whole name
    empty: str  # what a new sketch starts with
    about: str


ARDUINO = Language("Arduino C++", ".ino", "void setup() {\n}\n\nvoid loop() {\n}\n",
                   "A .ino with setup() and loop(), and the Arduino libraries")
C = Language("Arduino C", ".c", C_MAIN_TEMPLATE, "A .c with main() that works with the chip's registers, through avr-libc")
MICROPYTHON = Language("MicroPython", PYTHON_MAIN, MICROPYTHON_STARTER,
                       "A main.py. The board runs it at every start, and the Serial tab has its >>> prompt")
MICROBIT_PYTHON = Language("MicroPython", PYTHON_MAIN, 'from microbit import *\n\nprint("Hello from MicroPython!")\n',
                           MICROPYTHON.about)
MICROBIT_CPP = Language("micro:bit C++", ".ino", '''#include "MicroBit.h"

MicroBit uBit;

int main() {
    uBit.init();

    while (true) {
        uBit.sleep(100);
    }
}
''', "The micro:bit's own runtime, MicroBit.h, with main() and uBit")
ALL = ARDUINO, C, MICROPYTHON, MICROBIT_PYTHON, MICROBIT_CPP
_OWN_RUNTIME = re.compile(r'^[ \t]*#[ \t]*include[ \t]*[<"]MicroBit\.h[>"]', re.M)
_COMMENTS = re.compile(r"//[^\n]*|/\*.*?(?:\*/|\Z)", re.S)


BY_WORD = {"arduino": "Arduino C++", "c": "Arduino C", "microbit": "micro:bit C++", "micropython": "MicroPython"}  # for `sim sketch`


def by_word(board_key: str, word: str) -> Language:
    """The language that an assistant names, for a board."""
    found = next((language for language in languages(board_key) if language.label == BY_WORD.get(word.lower())), None)
    if found is None:
        words = [name for name, label in BY_WORD.items() if any(language.label == label for language in languages(board_key))]
        raise ValueError(f"This board takes {names(board_key)}. Name one of: {', '.join(words)}")
    return found


def languages(board_key: str) -> tuple[Language, ...]:
    """What a board takes. Arduino C++ is the one to suggest."""
    if board_key in ESP_BOARDS:
        return ARDUINO, MICROPYTHON
    if board_key in MICROBITS:
        return ARDUINO, MICROBIT_CPP, MICROBIT_PYTHON
    return ARDUINO, C


def names(board_key: str) -> str:
    """Those of a board in words: Arduino C++, micro:bit C++ and MicroPython."""
    *rest, last = (language.label for language in languages(board_key))
    return f"{', '.join(rest)} and {last}"


def language_of(sketch, board_key: str = "") -> Language:
    """What a sketch is written in. MicroBit.h tells the micro:bit's own C++ from Arduino's, wherever it is included."""
    suffix = Path(sketch.name).suffix
    if suffix == ".py":
        return MICROBIT_PYTHON if board_key in MICROBITS else MICROPYTHON
    if suffix == ".c":
        return C
    if board_key in MICROBITS and any("MicroBit.h" in text and _OWN_RUNTIME.search(_COMMENTS.sub("", text))
                                      for name, text in sketch.all().items() if not name.endswith((".md", ".txt"))):
        return MICROBIT_CPP
    return ARDUINO
