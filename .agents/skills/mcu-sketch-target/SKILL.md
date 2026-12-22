---
name: mcu-sketch-target
description: "Resolve the selected MCU, framework and serial transport before choosing GPIO, libraries or wiring for this sketch."
---

# Board, framework and wiring in MCU Flasher

Use the current MCU Flasher GUI when it is available. Otherwise read `.mcu_flasher_build_cache/project_state.json` once,
read-only, for the active project. Report saved values as saved state. If the file or a requested value is
missing, say it is unavailable. If `hardware.board_selected` is false or `hardware.board_name` is null,
say no board is selected. If `hardware.mcu_connected` is false or `hardware.port` is null, say no MCU is
connected. Never infer a target from `platformio.ini`, installed packages, a filename or an older reply.

- `project_language` describes the sketch. `hardware.board_name`, `build_mcu`, `platform` and `fqbn` identify
  the selected target when those fields are present. Confirm the exact board revision or module with the user
  if the selection is too broad for a wiring decision. Use `hardware.port` for the device path and
  `hardware.baud_rate` for Serial Monitor. `hardware.upload_speed` is the transfer rate, when available.
- Use the exact board's pinout and chip, module or board documentation before proposing pins or wiring.
  Check header labels against GPIO numbers, voltage, input-only pins and pull resistors, boot strapping,
  pins reserved for flash or PSRAM, and any ADC and radio restrictions that apply to that exact chip.
  ESP32, ESP32-S2, ESP32-S3 and ESP32-C3 have different pin assignments. A family name alone is insufficient.

## Use the selected target

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

- Match the selected exact target and its declared `hardware.framework`. Check that each Arduino
  library supports the selected architecture and the API used in the source.
- Choose serial, native USB or a programmer according to the board and the available connection. Let MCU
  Flasher handle upload and reset signaling. An unplugged board can still be compiled for a selected target.
- `hardware.transport` is `wifi_ota` when `hardware.port` is an ESP32 or ESP8266 board's IP address: Upload then
  goes over Wi-Fi (ArduinoOTA) and Serial Monitor talks to the sketch's server on TCP port 5000. Keep
  `ArduinoOTA.begin()`, a frequent `ArduinoOTA.handle()`, the Wi-Fi network, its password and any OTA password in
  every sketch, or the board needs its USB cable for the next upload. Reset uses the USB port. See `wifi-ota`.
- A library the sketch needs that is not installed: name it and ask the user, then install it with
  `mcu-flasher library "NAME"` (`mcu-flasher-buttons`), never with arduino-cli, PlatformIO or by copying it into
  the sketch.
- The board's Arduino IDE options (PSRAM, Partition Scheme, CPU and flash frequency, USB CDC On Boot, Core Debug
  Level...) are the sketch's **Flavour**: read them with `mcu-flasher flavour` and change them with
  `mcu-flasher flavour MENU=OPTION` (`mcu-flasher-buttons`), never in `platformio.ini` or with build flags.
- One copy of each library builds: the board core's own (ArduinoOTA, WiFi, Servo...) before a downloaded one.
  The Build Console names duplicate copies, libraries the user turned off in **Resources > Installed** (builds
  leave them out), and headers only another core ships, such as `SoftwareSerial.h` on ESP32, with what to use.

### MicroPython

- For sketch upload, select the MicroPython board and the REPL port in **Controls**. The state's `fqbn` is
  the board's firmware ID (such as `ESP32_GENERIC_S3`). Upload writes MicroPython firmware first when the board
  runs something else; check that the on-device modules the sketch imports exist in that firmware.
- Choose device APIs for the chip and MicroPython port. Preserve the REPL and the console UART for upload
  and troubleshooting when adding a peripheral UART.

Record the chosen wiring as wiring comments (`sketch-schematic`), so the **Schematic** tab draws it.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
