"""Create-only sketch templates shared by the backend and project selector."""
from __future__ import annotations

import re
from pathlib import Path

from main.core.constants import is_application_codebase_dir
from main.core.sketch_project import ARDUINO, MICROPYTHON, MICROPYTHON_STARTER
from src.modules.micropython_tools import ensure_project_venv


# The two Standard Arduino main sketches New offers: Arduino C++ (.ino) and Arduino C (.c).
INO_MAIN_TEMPLATE = "void setup() {\n\n}\n\nvoid loop() {\n\n}\n"
C_MAIN_TEMPLATE = "#include <avr/io.h>\n\nint main(void) {\n    \n    while (1) {\n\n    }\n\n}\n"
C_BLINK_TEMPLATE = (
    "#include <avr/io.h>\n"
    "#include <util/delay.h>\n\n"
    "int main(void) {\n"
    "    DDRB |= (1 << PB5);\n"
    "    while (1) {\n"
    "        PORTB ^= (1 << PB5);\n"
    "        _delay_ms(1000);\n"
    "    }\n"
    "}\n"
)


def sanitized_project_name(name: str, fallback: str = "NewSketch") -> str:
    """Use one safe root filename for the folder, sources and quoted includes."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name.strip()) or fallback


# PLC: AVR assembly (GNU as, preprocessed for avr/io.h) whose global main replaces Arduino's.
S_MAIN_TEMPLATE = (
    "#include <avr/io.h>\n"
    "\n"
    ".global main\n"
    "main:\n"
    "\n"
    "loop:\n"
    "    rjmp loop\n"
)
S_BLINK_TEMPLATE = (
    "#include <avr/io.h>\n"
    "\n"
    ".global main\n"
    "main:\n"
    "    sbi _SFR_IO_ADDR(DDRB), PB5   ; LED pin (Uno and Nano pin 13) as output\n"
    "loop:\n"
    "    sbi _SFR_IO_ADDR(PINB), PB5   ; toggle the LED\n"
    "    rcall delay\n"
    "    rjmp loop\n"
    "\n"
    "delay:                            ; about 1 s at 16 MHz\n"
    "    ldi r18, 82\n"
    "1:  ldi r19, 255\n"
    "2:  ldi r20, 255\n"
    "3:  dec r20\n"
    "    brne 3b\n"
    "    dec r19\n"
    "    brne 2b\n"
    "    dec r18\n"
    "    brne 1b\n"
    "    ret\n"
)


def create_project_scaffold(
    parent_dir: str,
    name: str,
    *,
    include_h: bool = False,
    include_cpp: bool = False,
    template_type: str = "standard",
    language: str = ARDUINO,
    main_extension: str = ".ino",
) -> Path:
    """Write a new sketch folder, refusing any existing target directory."""
    clean_name = sanitized_project_name(name)
    target_dir = Path(parent_dir).resolve() / clean_name
    if is_application_codebase_dir(parent_dir) or is_application_codebase_dir(target_dir):
        raise ValueError("Cannot create sketch inside MCU Flasher application folder.")
    if language not in (ARDUINO, MICROPYTHON):
        raise ValueError("Choose Standard Arduino or MicroPython.")
    if language == ARDUINO and main_extension not in (".ino", ".c", ".S"):
        raise ValueError("Choose a .ino, .c or .S main sketch.")

    # This is the ownership gate: never adopt or overwrite an existing folder.
    target_dir.mkdir(parents=True, exist_ok=False)
    if language == MICROPYTHON:
        with (target_dir / "main.py").open("x", encoding="utf-8") as stream:
            stream.write(MICROPYTHON_STARTER)
        ensure_project_venv(target_dir)
        return target_dir
    header_include = f'#include "{clean_name}.h"\n' if include_h else ""
    if main_extension == ".S":
        # PLC: one AVR assembly main, no C or C++ helpers.
        body = S_BLINK_TEMPLATE if template_type == "blink" else S_MAIN_TEMPLATE
        with (target_dir / f"{clean_name}.S").open("x", encoding="utf-8") as stream:
            stream.write(body)
        return target_dir
    if main_extension == ".c":
        # Arduino C: plain AVR C with its own main(), no Arduino core calls and nothing from C++.
        body = C_BLINK_TEMPLATE if template_type == "blink" else C_MAIN_TEMPLATE
        files = {f"{clean_name}.c": (header_include + "\n" if header_include else "") + body}
        if include_h:
            files[f"{clean_name}.h"] = "#pragma once\n"
        for filename, content in files.items():
            with (target_dir / filename).open("x", encoding="utf-8") as stream:
                stream.write(content)
        return target_dir
    if template_type == "bare":
        body = (
            "void setup() {\n"
            "  \n"
            "}\n\n"
            "void loop() {\n"
            "  \n"
            "}\n"
        )
    elif template_type == "blink":
        body = (
            "void setup() {\n"
            "  pinMode(LED_BUILTIN, OUTPUT);\n"
            "}\n\n"
            "void loop() {\n"
            "  digitalWrite(LED_BUILTIN, HIGH);\n"
            "  delay(1000);\n"
            "  digitalWrite(LED_BUILTIN, LOW);\n"
            "  delay(1000);\n"
            "}\n"
        )
    else:
        body = INO_MAIN_TEMPLATE

    files = {f"{clean_name}.ino": (header_include + "\n" if header_include else "") + body}
    if include_h:
        files[f"{clean_name}.h"] = "#pragma once\n"
    if include_cpp:
        files[f"{clean_name}.cpp"] = header_include
    for filename, content in files.items():
        with (target_dir / filename).open("x", encoding="utf-8") as stream:
            stream.write(content)
    return target_dir
