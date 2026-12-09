---
name: sketch-workflow
description: "Edit a root MCU Flasher sketch and use its live target, build logs and AI Changes history; start here for any firmware task or a failed Compile or Upload."
---

# Sketch workflow in MCU Flasher

Open the current project's `AGENTS.md` and work from its sketch root. Preserve unrelated source and existing
user instructions. MCU Flasher handles Compile, Upload and Reset when the user invokes those actions.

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
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Arduino C++ or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Arduino C++

- The main sketch is `<folder name>.ino` with one top-level `setup()` and one `loop()`. In a temporary
  Ghost Sketch, keep the existing `.ino` entry point. MCU Flasher aligns its name with the folder on Save.
- Edit related root `.ino`, `.cpp`, `.c`, `.h` and `.hpp` files when needed. Preserve the main entry point
  and keep Arduino libraries compatible with the selected board and framework.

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

**Compile** checks the saved root `.py` files with `mpy-cross`. In **Controls**, a MicroPython sketch uses
MicroPython's own boards, each named with its firmware ID: ESP32 / WROOM (`ESP32_GENERIC`), ESP32-S2 (`ESP32_GENERIC_S2`), ESP32-S3 (`ESP32_GENERIC_S3`), ESP32-C2 (`ESP32_GENERIC_C2`), ESP32-C3 (`ESP32_GENERIC_C3`), ESP32-C5 (`ESP32_GENERIC_C5`), ESP32-C6 (`ESP32_GENERIC_C6`), ESP32-H2 (`ESP32_GENERIC_H2`), ESP32-P4 (`ESP32_GENERIC_P4`), ESP8266 (`ESP8266_GENERIC`).
**Upload** copies those Python files over the serial REPL to that board, already running MicroPython, then
restarts the interpreter. For runtime exceptions or missing device imports, read the traceback in **Serial Monitor**.
Install ESP-IDF through Bootstrap before creating or opening a MicroPython sketch; that setup also prepares every
board's firmware. The **MicroPython Firmware** actions flash it to the selected board. Keep firmware flashing
separate from uploading a sketch.

## Current hardware and recent results

Use the current MCU Flasher GUI when it is available. Otherwise read `.mcu_flasher_build_cache/project_state.json` once,
read-only, for the active project. Report saved values as saved state. If the file or a requested value is
missing, say it is unavailable. If `hardware.board_selected` is false or `hardware.board_name` is null,
say no board is selected. If `hardware.mcu_connected` is false or `hardware.port` is null, say no MCU is
connected. Never infer a target from `platformio.ini`, installed packages, a filename or an older reply.

For a reported Compile, Upload or Reset issue, use the latest **Build Console** output or
`.mcu_flasher_build_cache/dbs_notif.json` (read-only). Check that the log is from the current attempt before changing source.
Use `.mcu_flasher_build_cache/.mcu_ai_edits/M-D-YY/sessionN/editN.txt` only when asked to recover or compare an AI edit. Read the
requested copy and leave the backup intact. Never read `.mcu_flasher_build_cache/.mcu_ai_edits/.state`. The user can revert from **AI Changes**.

Keep edits at the sketch root. Use project-relative paths. Leave parent and sibling projects alone.
Keep `.mcu_flasher_build_cache/`, `.pio/`, `.venv/`, `.venv-previous-*/`, `.vscode/`, `.clangd/`, `.opencode/`,
`.claude/` and `.agents/` under application or tool ownership. Use only the documented read-only state,
notifications and recovery files when the task needs them.

## Related skills

- `mcu-sketch-target` before choosing pins, libraries or wiring for the selected board.
- `sketch-schematic` whenever code adds or changes hardware: give each pin declaration a wiring comment.
- `html-preview` for a web page the board serves, so **HTML Preview** shows it before upload.
- `serial-monitor-output` for diagnostic output, baud, colors and log names.
- `wifi-ota` when the board uploads or reports over Wi-Fi: ArduinoOTA, the Serial Monitor server on port 5000
  and separate logs.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
