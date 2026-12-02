"""Portable instructions for the project root and each assistant's skills folder."""
from __future__ import annotations

from main.core.constants import (
    AI_PROJECT_STORAGE_DIR, ARDUINO_IDE_BAUD_RATES, MICROPYTHON_REPL_BAUD, PROJECT_BUILD_CACHE_DIR,
)


SKILL_NAMES = ("sketch-workflow", "mcu-sketch-target", "serial-monitor-output")
SKILL_MARKER = "Generated automatically by MCU Flash GUI"
_STATE = f"{PROJECT_BUILD_CACHE_DIR}/project_state.json"
_NOTIFICATIONS = f"{PROJECT_BUILD_CACHE_DIR}/dbs_notif.json"
_HISTORY = f"{PROJECT_BUILD_CACHE_DIR}/{AI_PROJECT_STORAGE_DIR}"

_HARDWARE = f"""Use the current MCU Flasher GUI when it is available. Otherwise read `{_STATE}` once,
read-only, for the active project. Report saved values as saved state. If the file or a requested value is
missing, say it is unavailable. If `hardware.board_selected` is false or `hardware.board_name` is null,
say no board is selected. If `hardware.mcu_connected` is false or `hardware.port` is null, say no MCU is
connected. Never infer a target from `platformio.ini`, installed packages, a filename or an older reply."""

_PROTECTED = f"""Keep edits at the sketch root. Use project-relative paths. Leave parent and sibling projects alone.
Keep `{PROJECT_BUILD_CACHE_DIR}/`, `.pio/`, `.venv/`, `.venv-previous-*/`, `.vscode/`, `.clangd/`, `.opencode/`,
`.claude/` and `.agents/` under application or tool ownership. Use only the documented read-only state,
notifications and recovery files when the task needs them."""

_ARDUINO_FILES = """- The main sketch is `<folder name>.ino` with one top-level `setup()` and one `loop()`. In a temporary
  Ghost Sketch, keep the existing `.ino` entry point. MCU Flasher aligns its name with the folder on Save.
- Edit related root `.ino`, `.cpp`, `.c`, `.h` and `.hpp` files when needed. Preserve the main entry point
  and keep Arduino libraries compatible with the selected board and framework."""

_MICROPYTHON_FILES = """- `main.py` is the boot entry point. If it launches an imported sketch script, follow the referenced root
  file for the sketch's behavior and preserve the launcher. An existing `boot.py` runs during startup.
- Use MicroPython built-ins and board APIs such as `machine`. Put supporting `.py` modules at the root
  so Upload sends them alongside `main.py`. Choose dependencies that run on the board's MicroPython port.
  The sketch's `.venv` holds host tools such as `mpy-cross` and `mpremote`. Packages there are host-only."""

_ARDUINO_RUN = """Select the exact board and framework in **Controls** for **Compile**. **Upload** uses the selected
target's transport and needs the corresponding connection. Use **Build Console** for file and line diagnostics
and upload results. Use **Serial Monitor** for behavior after a successful upload."""

_MICROPYTHON_RUN = """**Compile** checks the saved root `.py` files with `mpy-cross`. Select a board with a MicroPython-compatible MCU in **Controls**.
**Upload** copies those Python files over the serial REPL to an exact ESP32-family target already running
MicroPython, then restarts the interpreter. For runtime exceptions or missing device imports, read the traceback
in **Serial Monitor**. Install ESP-IDF through Bootstrap before creating or opening a MicroPython sketch. The
**MicroPython Firmware** actions build or replace the board interpreter for ESP32 Dev Module or
ESP32-S3-DevKitC-1. Keep firmware flashing separate from uploading a sketch."""

_RECOVERY = f"""For a reported Compile, Upload or Reset issue, use the latest **Build Console** output or
`{_NOTIFICATIONS}` (read-only). Check that the log is from the current attempt before changing source.
Use `{_HISTORY}/M-D-YY/sessionN/editN.txt` only when asked to recover or compare an AI edit. Read the
requested copy and leave the backup intact. Never read `{_HISTORY}/.state`. The user can revert from **AI Changes**."""

_CHOOSE_LANGUAGE = f"""These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `{_STATE}` when available. Use the matching Arduino C++ or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board."""


def project_instructions(*, micropython: bool) -> str:
    language = "MicroPython" if micropython else "Arduino C++"
    files = _MICROPYTHON_FILES if micropython else _ARDUINO_FILES
    workflow = _MICROPYTHON_RUN if micropython else _ARDUINO_RUN
    return f"""# MCU Flasher Project Instructions

## {language} sketch

{files}
- Edit root text notes when the user asks for them.

## Board and connection

{_HARDWARE}

## Build and diagnose

{workflow}
The user runs Compile, Upload and Reset in MCU Flasher. Keep assistant work on source edits and diagnosis.

{_RECOVERY}

## Project boundaries

{_PROTECTED}

Use `sketch-workflow` for editing and troubleshooting, `mcu-sketch-target` for board and wiring decisions,
and `serial-monitor-output` for diagnostic output and monitor input.

"""


def _language_sections(micropython: bool | None, arduino: str, python: str) -> str:
    if micropython is None:
        return f"{_CHOOSE_LANGUAGE}\n\n### Arduino C++\n\n{arduino}\n\n### MicroPython\n\n{python}"
    return python if micropython else arduino


def _skill(name: str, description: str, body: str) -> str:
    return (f'---\nname: {name}\ndescription: "{description}"\n---\n\n'
            f"{body}\n\n---\n*{SKILL_MARKER} for MCU Flasher sketch assistants.*\n")


def sketch_skills(*, micropython: bool | None = False) -> dict[str, str]:
    """Render one project language, or both for an assistant's shared skill store."""
    workflow = f"""# Sketch workflow in MCU Flasher

Open the current project's `AGENTS.md` and work from its sketch root. Preserve unrelated source and existing
user instructions. MCU Flasher handles Compile, Upload and Reset when the user invokes those actions.

## Source files and verification

{_language_sections(micropython, f"{_ARDUINO_FILES}\n\n{_ARDUINO_RUN}", f"{_MICROPYTHON_FILES}\n\n{_MICROPYTHON_RUN}")}

## Current hardware and recent results

{_HARDWARE}

{_RECOVERY}

{_PROTECTED}"""

    target = f"""# Board, framework and wiring in MCU Flasher

{_HARDWARE}

- `project_language` describes the sketch. `hardware.board_name`, `build_mcu`, `platform` and `fqbn` identify
  the selected target when those fields are present. Confirm the exact board revision or module with the user
  if the selection is too broad for a wiring decision. Use `hardware.port` for the device path and
  `hardware.baud_rate` for Serial Monitor. `hardware.upload_speed` is the transfer rate, when available.
- Use the exact board's pinout and chip, module or board documentation before proposing pins or wiring.
  Check header labels against GPIO numbers, voltage, input-only pins and pull resistors, boot strapping,
  pins reserved for flash or PSRAM, and any ADC and radio restrictions that apply to that exact chip.
  ESP32, ESP32-S2, ESP32-S3 and ESP32-C3 have different pin assignments. A family name alone is insufficient.

## Use the selected target

{_language_sections(micropython, _ARDUINO_TARGET, _MICROPYTHON_TARGET)}"""

    serial = f"""# Serial Monitor output

## Port, rate and program output

{_language_sections(micropython, _ARDUINO_SERIAL, _MICROPYTHON_SERIAL)}

## Monitor behavior

- Check the current monitor rate in the GUI or read `{_STATE}` for `hardware.baud_rate`. The Send control
  adds the selected line ending. Handle that ending in the sketch and keep the main loop responsive.
- The monitor adds timestamps when enabled. `ESC[2J` clears the display when its ANSI clear option is enabled.
- Use ANSI SGR for color when requested. End colored output with `ESC[0m` so the next line starts plain.

| SGR codes | Meaning |
|---|---|
| 0 | Reset formatting |
| 30-37, 90-97 | Normal and bright text |
| 40-47, 100-107 | Normal and bright backgrounds |
| 39, 49 | Default text or background |
| 38;5;n / 48;5;n, 38;2;r;g;b / 48;2;r;g;b | 256-color and truecolor text or background |"""
    return {
        "sketch-workflow": _skill("sketch-workflow", "Edit a root MCU Flasher sketch and use its live target, build logs and AI Changes history.", workflow),
        "mcu-sketch-target": _skill("mcu-sketch-target", "Resolve the selected MCU, framework and serial transport before choosing GPIO, libraries or wiring.", target),
        "serial-monitor-output": _skill("serial-monitor-output", "Write and troubleshoot sketch output in MCU Flasher Serial Monitor, including baud, line endings and ANSI colors.", serial),
    }


_ARDUINO_TARGET = """- Match the selected exact target and its declared `hardware.framework`. Check that each Arduino
  library supports the selected architecture and the API used in the source.
- Choose serial, native USB or a programmer according to the board and the available connection. Let MCU
  Flasher handle upload and reset signaling. An unplugged board can still be compiled for a selected target."""

_MICROPYTHON_TARGET = """- For sketch upload, select the exact ESP32-family board and the REPL port in **Controls**. Confirm the
  board is already running MicroPython and has the on-device modules the sketch imports.
- Choose device APIs for the chip and MicroPython port. Preserve the REPL and the console UART for upload
  and troubleshooting when adding a peripheral UART."""

_ARDUINO_SERIAL = f"""- Use `Serial.begin(rate)` and `Serial.print()` or `Serial.println()` in Arduino C++. After a successful
  upload, MCU Flasher follows the sketch's detected baud. Keep the rate explicit. The monitor supports
  {', '.join(map(str, ARDUINO_IDE_BAUD_RATES))}.
- On AVR, use `F("message")` for fixed diagnostic text when SRAM is limited.

```cpp
inline void ansiSet(Print &out, uint8_t fg, uint8_t bg) {{
  out.print("\\033["); out.print(fg); out.print(';'); out.print(bg); out.print('m');
}}
// ansiSet(Serial, 97, 44); Serial.print(F("Ready")); Serial.println("\\033[0m");
```"""

_MICROPYTHON_SERIAL = rf"""- Use `print()` for the board console. MCU Flasher opens the ESP32 MicroPython REPL for sketch upload at
  {MICROPYTHON_REPL_BAUD} baud and sets the monitor to that rate after a successful upload. A `machine.UART` used for a
  peripheral can have its own rate and pins.
- A traceback in **Serial Monitor** reports program execution on the board. Check the referenced source file
  and on-device module availability if a sketch compiled but fails to run.

```python
print("\x1b[32mReady\x1b[0m")
```"""
