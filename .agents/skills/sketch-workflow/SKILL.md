---
name: sketch-workflow
description: "Edit a root MCU Flasher sketch and use its live target, build logs and AI Changes history; start here for any firmware task or a failed Compile or Upload."
---

# Sketch workflow in MCU Flasher

Open the current project's `AGENTS.md` and work from its sketch root. Preserve unrelated source and existing
user instructions. Clean, Compile and Upload run in MCU Flasher, never in your terminal: `mcu-flasher-buttons`.

## One AI at a time

Only one AI changes a sketch at a time. Before you change a file, read the JSON files in
`.mcu_flasher_build_cache/ai_working/` (read-only; none there means no other AI). A file whose `slot` is not your
`MCU_FLASHER_AI_SLOT` environment variable and whose `busy_until` (Unix seconds) is later than the current time is
another AI at work on this sketch: its `agent` in MCU Flasher's `where` pane. Then change nothing: tell the user
which AI is working and ask them to repeat the task when it has finished. You may use other AIs as subagents, such
as `codex exec` started by Claude: they inherit your `MCU_FLASHER_AI_SLOT` and count as you. Tell a subagent in its
prompt that it works for you, and pass it the variable if its tool does not pass your environment on.

## Source files and verification

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

- The main sketch is `<folder name>.ino` with one top-level `setup()` and one `loop()`, or, for an
  Arduino C sketch, `<folder name>.c` with one top-level `int main(void)`, or, for a PLC sketch,
  `<folder name>.S` that exports `main`. A sketch keeps exactly one main: when two root files (`.ino`, `.c` or
  `.S`) each define one, MCU Flasher shows both names bold red and
  refuses Compile and Upload until the user deletes one. In a temporary Ghost Sketch, keep the existing `.ino` entry
  point. MCU Flasher aligns the main's name with the folder on Save.
- Arduino C (the main is a `.c`): Everything remains 100% C, with no C++ dependencies. Use C headers such as
  `<avr/io.h>` and `<util/delay.h>`, never Arduino's C++ API (`Serial`, `String`, classes) or a `.cpp` or `.hpp`
  helper. A `.c` main replaces Arduino's own `main()`, so it suits AVR boards such as the Uno and Nano.
- PLC (the main is `<folder name>.S`): AVR assembly in GNU `as` syntax, preprocessed, so
  `#include <avr/io.h>` and `_SFR_IO_ADDR(PORTB)` work. Keep exactly one `.global main` with its `main:` label,
  write no C or C++ source, and keep helper `.S` files in `src/S`. It runs on AVR boards (Uno, Nano, Mega);
  MCU Flasher refuses Compile and Upload on other boards.
- Keep helpers in their `src/` folders (MCU Flasher moves root ones there when the sketch opens): headers in
  `src/h`, C++ headers in `src/hpp`, C++ sources in `src/cpp`, C sources in `src/c` and assembly (`.S`) in `src/S`.
  The `.ino` includes `"src/h/NAME.h"`, and `src/cpp/NAME.cpp` or `src/c/NAME.c` includes `"../h/NAME.h"`.
  Preserve the main entry point and keep Arduino libraries compatible with the selected board and framework.
- Root `.md` files are notes: they are never compiled or uploaded.
- Never write Wi-Fi passwords, API keys or tokens into a file. Use a Secret Key by its name, which the build
  defines as a string macro: `WiFi.begin(WIFI_SSID, WIFI_PASSWORD);`. Ask the user to add a missing key under
  **SECRET KEY**.

Select the exact board and framework in **Controls** for **Compile**. **Upload** uses the selected
target's transport and needs the corresponding connection: a USB port, or for an ESP32 or ESP8266 sketch that runs
ArduinoOTA, the board's Wi-Fi (OTA) port (`wifi-ota`). Use **Build Console** for file and line diagnostics
and upload results. Use **Serial Monitor** for behavior after a successful upload.

### MicroPython

- `main.py` is the boot entry point. If it launches an imported sketch script, follow the referenced root
  file for the sketch's behavior and preserve the launcher. An existing `boot.py` runs during startup.
- Use MicroPython built-ins and board APIs such as `machine`. Put supporting `.py` modules at the root
  so Upload sends them alongside `main.py`. Choose dependencies that run on the board's MicroPython port.
  The sketch's `.venv` holds host tools such as `mpy-cross` and `mpremote`. Packages there are host-only.
- Never write Wi-Fi passwords, API keys or tokens into a file. Use a Secret Key by its name from the
  `secret_keys` module Upload sends with the program: `from secret_keys import WIFI_PASSWORD`. Ask the user to
  add a missing key under **SECRET KEY**.

**Compile** checks the saved root `.py` files with `mpy-cross`. In **Controls**, a MicroPython sketch uses
MicroPython's own boards, each named with its firmware ID: ESP32 / WROOM (`ESP32_GENERIC`), ESP32-S2 (`ESP32_GENERIC_S2`), ESP32-S3 (`ESP32_GENERIC_S3`), ESP32-C2 (`ESP32_GENERIC_C2`), ESP32-C3 (`ESP32_GENERIC_C3`), ESP32-C5 (`ESP32_GENERIC_C5`), ESP32-C6 (`ESP32_GENERIC_C6`), ESP32-H2 (`ESP32_GENERIC_H2`), ESP32-P4 (`ESP32_GENERIC_P4`), ESP8266 (`ESP8266_GENERIC`).
**Upload** copies those Python files over the serial REPL to that board, then restarts the interpreter; on the
board's Wi-Fi port it does the same through WebREPL (see `wifi-ota`). A board running other firmware, or the
generic ESP32-S3 build for the other PSRAM type, first gets the MicroPython firmware its chip needs. The
**Build Console** then shows what the board reported in **Actual Board** (MicroPython version, CPU, flash, RAM
heap, filesystem) and RAM and Flash rows for the heap and the files. For runtime exceptions or missing device
imports, read the traceback in **Serial Monitor**.
Install ESP-IDF through Bootstrap before creating or opening a MicroPython sketch; that setup also prepares every
board's firmware. The **MicroPython Firmware** actions flash it to the selected board. Keep firmware flashing
separate from uploading a sketch.

## Current hardware and recent results

Use the current MCU Flasher GUI when it is available. Otherwise read `.mcu_flasher_build_cache/project_state.json` once,
read-only, for the active project. Report saved values as saved state. If the file or a requested value is
missing, say it is unavailable. If `hardware.board_selected` is false or `hardware.board_name` is null,
say no board is selected. If `hardware.mcu_connected` is false or `hardware.port` is null, say no MCU is
connected. Never infer a target from `platformio.ini`, installed packages, a filename or an older reply.

You may read what **Build Console** and **Serial Monitor** show, without asking: `.mcu_flasher_build_cache/build_console.log`
and `.mcu_flasher_build_cache/serial_monitor.log` (read-only, newest output last). Each follows its monitor within about a second, holds its
latest 256 KB, empties when the monitor is cleared and starts afresh when another sketch opens.

For a reported Compile, Upload or Reset issue, read `.mcu_flasher_build_cache/build_console.log` (the current **Build Console**)
or `.mcu_flasher_build_cache/dbs_notif.json` (read-only). Check that the log is from the current attempt before changing source.
For the board's behavior after an upload, its prints, errors and tracebacks, read `.mcu_flasher_build_cache/serial_monitor.log`.
Use `.mcu_flasher_build_cache/.mcu_ai_edits/M-D-YY/sessionN/editN.txt` only when asked to recover or compare an AI edit. Read the
requested copy and leave the backup intact. Never read `.mcu_flasher_build_cache/.mcu_ai_edits/.state`. The user can revert from **AI Changes**.

Keep edits at the sketch root, with helpers in its `src/h`, `src/hpp`, `src/cpp`, `src/c` and `src/S`
and a Web Bundle's files in `data/`. Use project-relative paths. Leave parent and sibling projects alone.
Keep `.mcu_flasher_build_cache/`, `.pio/`, `.venv/`, `.venv-previous-*/`, `.vscode/`, `.clangd/`, `.opencode/`,
`.claude/` and `.agents/` under application or tool ownership. Use only the documented read-only state,
monitor logs, notifications and recovery files when the task needs them.

## Related skills

- `mcu-flasher-buttons` to clean, compile or upload the sketch, so the user watches it in **Build Console**.
- `mcu-sketch-target` before choosing pins, libraries or wiring for the selected board.
- `sketch-schematic` whenever code adds or changes hardware: give each pin declaration a wiring comment.
- `html-preview` for any web page the board serves: it goes in the sketch's Web Bundle (`data/`), never in the
  `.ino`, a header or a `.cpp`, and **HTML Preview** shows it before upload.
- `serial-monitor-output` for diagnostic output, baud, colors and log names.
- `wifi-ota` when the board uploads or reports over Wi-Fi: ArduinoOTA and the Serial Monitor server on port 5000,
  or MicroPython's WebREPL on port 8266; commands from **Send**, and separate logs.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
