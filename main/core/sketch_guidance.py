"""Portable instructions for the project root and each assistant's skills folder."""
from __future__ import annotations

from main.core.constants import (
    AI_PROJECT_STORAGE_DIR, ARDUINO_IDE_BAUD_RATES, MICROPYTHON_REPL_BAUD, PROJECT_BUILD_CACHE_DIR,
)
from src.modules.ai_prompt_context import SLOT_VARIABLE
from src.modules.micropython_tools import BOARDS


SKILL_NAMES = ("sketch-workflow", "mcu-flasher-buttons", "mcu-sketch-target", "serial-monitor-output", "wifi-ota",
               "html-preview", "sketch-schematic")
SKILL_MARKER = "Generated automatically by MCU Flash GUI"
_STATE = f"{PROJECT_BUILD_CACHE_DIR}/project_state.json"
_NOTIFICATIONS = f"{PROJECT_BUILD_CACHE_DIR}/dbs_notif.json"
_HISTORY = f"{PROJECT_BUILD_CACHE_DIR}/{AI_PROJECT_STORAGE_DIR}"
_BUILD_LOG = f"{PROJECT_BUILD_CACHE_DIR}/build_console.log"  # Written by main/qt/monitor_logs.py.
_SERIAL_LOG = f"{PROJECT_BUILD_CACHE_DIR}/serial_monitor.log"

_HARDWARE = f"""Use the current MCU Flasher GUI when it is available. Otherwise read `{_STATE}` once,
read-only, for the active project. Report saved values as saved state. If the file or a requested value is
missing, say it is unavailable. If `hardware.board_selected` is false or `hardware.board_name` is null,
say no board is selected. If `hardware.mcu_connected` is false or `hardware.port` is null, say no MCU is
connected. Never infer a target from `platformio.ini`, installed packages, a filename or an older reply."""

_PROTECTED = f"""Keep edits at the sketch root, with helpers in its `src/h`, `src/hpp`, `src/cpp`, `src/c` and `src/S`
and a Web Bundle's files in `data/`. Use project-relative paths. Leave parent and sibling projects alone.
Keep `{PROJECT_BUILD_CACHE_DIR}/`, `.pio/`, `.venv/`, `.venv-previous-*/`, `.vscode/`, `.clangd/`, `.opencode/`,
`.claude/` and `.agents/` under application or tool ownership. Use only the documented read-only state,
monitor logs, notifications and recovery files when the task needs them."""

_ONE_AI = f"""Only one AI changes a sketch at a time. Before you change a file, read the JSON files in
`{PROJECT_BUILD_CACHE_DIR}/ai_working/` (read-only; none there means no other AI). A file whose `slot` is not your
`{SLOT_VARIABLE}` environment variable and whose `busy_until` (Unix seconds) is later than the current time is
another AI at work on this sketch: its `agent` in MCU Flasher's `where` pane. Then change nothing: tell the user
which AI is working and ask them to repeat the task when it has finished. You may use other AIs as subagents, such
as `codex exec` started by Claude: they inherit your `{SLOT_VARIABLE}` and count as you. Tell a subagent in its
prompt that it works for you, and pass it the variable if its tool does not pass your environment on."""

_ARDUINO_FILES = """- The main sketch is `<folder name>.ino` with one top-level `setup()` and one `loop()`, or, for an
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
  **SECRET KEY**."""

_MICROPYTHON_FILES = """- `main.py` is the boot entry point. If it launches an imported sketch script, follow the referenced root
  file for the sketch's behavior and preserve the launcher. An existing `boot.py` runs during startup.
- Use MicroPython built-ins and board APIs such as `machine`. Put supporting `.py` modules at the root
  so Upload sends them alongside `main.py`. Choose dependencies that run on the board's MicroPython port.
  The sketch's `.venv` holds host tools such as `mpy-cross` and `mpremote`. Packages there are host-only.
- Never write Wi-Fi passwords, API keys or tokens into a file. Use a Secret Key by its name from the
  `secret_keys` module Upload sends with the program: `from secret_keys import WIFI_PASSWORD`. Ask the user to
  add a missing key under **SECRET KEY**."""

_ARDUINO_RUN = """Select the exact board and framework in **Controls** for **Compile**. **Upload** uses the selected
target's transport and needs the corresponding connection: a USB port, or for an ESP32 or ESP8266 sketch that runs
ArduinoOTA, the board's Wi-Fi (OTA) port (`wifi-ota`). Use **Build Console** for file and line diagnostics
and upload results. Use **Serial Monitor** for behavior after a successful upload."""

_MICROPYTHON_BOARDS = ", ".join(f"{board.name} (`{board.id}`)" for board in BOARDS)

_MICROPYTHON_RUN = f"""**Compile** checks the saved root `.py` files with `mpy-cross`. In **Controls**, a MicroPython sketch uses
MicroPython's own boards, each named with its firmware ID: {_MICROPYTHON_BOARDS}.
**Upload** copies those Python files over the serial REPL to that board, then restarts the interpreter; on the
board's Wi-Fi port it does the same through WebREPL (see `wifi-ota`). A board running other firmware, or the
generic ESP32-S3 build for the other PSRAM type, first gets the MicroPython firmware its chip needs. The
**Build Console** then shows what the board reported in **Actual Board** (MicroPython version, CPU, flash, RAM
heap, filesystem) and RAM and Flash rows for the heap and the files. For runtime exceptions or missing device
imports, read the traceback in **Serial Monitor**.
Install ESP-IDF through Bootstrap before creating or opening a MicroPython sketch; that setup also prepares every
board's firmware. The **MicroPython Firmware** actions flash it to the selected board. Keep firmware flashing
separate from uploading a sketch."""

_BUTTONS = """Press MCU Flasher's **Clean**, **Compile** and **Upload** buttons with the `mcu-flasher` command
(`mcu-flasher-buttons`): the user watches the action in **Build Console** while it runs, and the command prints
its outcome for you. Never build, upload or clean the sketch yourself with PlatformIO, arduino-cli, esptool,
mpy-cross or mpremote: MCU Flasher owns those tools, the selected board and port, and the serial connection.
**Reset** and the MicroPython firmware actions stay with the user."""

_MONITORS = f"""You may read what **Build Console** and **Serial Monitor** show, without asking: `{_BUILD_LOG}`
and `{_SERIAL_LOG}` (read-only, newest output last). Each follows its monitor within about a second, holds its
latest 256 KB, empties when the monitor is cleared and starts afresh when another sketch opens."""
_MONITORS_ITEM = "- " + _MONITORS.replace("\n", "\n  ")

_RECOVERY = f"""For a reported Compile, Upload or Reset issue, read `{_BUILD_LOG}` (the current **Build Console**)
or `{_NOTIFICATIONS}` (read-only). Check that the log is from the current attempt before changing source.
For the board's behavior after an upload, its prints, errors and tracebacks, read `{_SERIAL_LOG}`.
Use `{_HISTORY}/M-D-YY/sessionN/editN.txt` only when asked to recover or compare an AI edit. Read the
requested copy and leave the backup intact. Never read `{_HISTORY}/.state`. The user can revert from **AI Changes**."""

_CHOOSE_LANGUAGE = f"""These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `{_STATE}` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board."""


def project_instructions(*, micropython: bool) -> str:
    language = "MicroPython" if micropython else "Standard Arduino"
    files = _MICROPYTHON_FILES if micropython else _ARDUINO_FILES
    workflow = _MICROPYTHON_RUN if micropython else _ARDUINO_RUN
    return f"""# MCU Flasher Project Instructions

## {language} sketch

{files}
- Edit root text and Markdown notes when the user asks for them.

## Board and connection

{_HARDWARE}

## Build and diagnose

{workflow}
{_BUTTONS}

{_MONITORS}

{_RECOVERY}

## Project boundaries

{_PROTECTED}

## One AI at a time

{_ONE_AI}

Use `sketch-workflow` for editing and troubleshooting, `mcu-flasher-buttons` to clean, compile or upload,
`mcu-sketch-target` for board and pin decisions,
`serial-monitor-output` for diagnostic output, monitor input and log names, `wifi-ota` for Wi-Fi uploads and for
reading or commanding a board without its USB cable, `html-preview` for web pages the board serves (always in
the sketch's Web Bundle, `data/`), and
`sketch-schematic` for the wiring comments that draw the **Schematic**.

"""


def _language_sections(micropython: bool | None, arduino: str, python: str) -> str:
    if micropython is None:
        return f"{_CHOOSE_LANGUAGE}\n\n### Standard Arduino\n\n{arduino}\n\n### MicroPython\n\n{python}"
    return python if micropython else arduino


def _skill(name: str, description: str, body: str) -> str:
    return (f'---\nname: {name}\ndescription: "{description}"\n---\n\n'
            f"{body}\n\n---\n*{SKILL_MARKER} for MCU Flasher sketch assistants.*\n")


def sketch_skills(*, micropython: bool | None = False) -> dict[str, str]:
    """Render one project language, or both for an assistant's shared skill store."""
    files = _language_sections(micropython, _ARDUINO_FILES + "\n\n" + _ARDUINO_RUN, _MICROPYTHON_FILES + "\n\n" + _MICROPYTHON_RUN)
    workflow = f"""# Sketch workflow in MCU Flasher

Open the current project's `AGENTS.md` and work from its sketch root. Preserve unrelated source and existing
user instructions. Clean, Compile and Upload run in MCU Flasher, never in your terminal: `mcu-flasher-buttons`.

## One AI at a time

{_ONE_AI}

## Source files and verification

{files}

## Current hardware and recent results

{_HARDWARE}

{_MONITORS}

{_RECOVERY}

{_PROTECTED}

## Related skills

- `mcu-flasher-buttons` to clean, compile or upload the sketch, so the user watches it in **Build Console**.
- `mcu-sketch-target` before choosing pins, libraries or wiring for the selected board.
- `sketch-schematic` whenever code adds or changes hardware: give each pin declaration a wiring comment.
- `html-preview` for any web page the board serves: it goes in the sketch's Web Bundle (`data/`), never in the
  `.ino`, a header or a `.cpp`, and **HTML Preview** shows it before upload.
- `serial-monitor-output` for diagnostic output, baud, colors and log names.
- `wifi-ota` when the board uploads or reports over Wi-Fi: ArduinoOTA and the Serial Monitor server on port 5000,
  or MicroPython's WebREPL on port 8266; commands from **Send**, and separate logs."""

    buttons = f"""# MCU Flasher's buttons: Clean, Compile, Upload, Web Bundle, libraries and Flavour

{_BUTTONS}

Run the command in the sketch folder (or below it). It presses the button for the sketch MCU Flasher has open,
exactly as a click would, waits until the action ends, then prints the **Build Console**'s last lines and the
outcome:

- `mcu-flasher compile` saves the editor's files and compiles for the board selected in **Controls**.
- `mcu-flasher upload` saves, compiles when the source changed, and uploads through the selected port: USB, or a
  board's Wi-Fi (OTA) port (`wifi-ota`). Upload writes a real board, so press it only when the user asked for
  an upload or agreed to one.
- `mcu-flasher clean` clears this sketch's build caches (a MicroPython sketch rebuilds its `.venv`, which needs
  internet), without the question the button asks. Use it for a stale or broken build, or when the user asks.
- `mcu-flasher web-bundle` adds the sketch's **Web Bundle** as the tab bar's **+** chip does: `data/index.html`,
  `data/style.css` and `data/app.js` from MCU Flasher's template, opened in the editor, while files that already
  exist stay as they are. Run it before writing a web page the board serves (`html-preview`); it needs no board.
- `mcu-flasher library "NAME"` installs an Arduino library from the Arduino library index, as the Library
  Manager's **Download** does, into MCU Flasher's libraries, where every Compile finds it. NAME is the library's
  name (`mcu-flasher library "Adafruit NeoPixel"`) or one of its headers (`Adafruit_NeoPixel.h`); add `@VERSION`
  for a release other than the latest (`mcu-flasher library "Servo@1.2.1"`). Run it only when the user asks for a
  library or agrees to one: name the library and ask first. When the name fits several libraries, it prints the
  close names: ask the user which one. Never install a library with arduino-cli or PlatformIO, or download one
  into the sketch yourself. MicroPython sketches have no Arduino libraries.
- `mcu-flasher flavour` prints the sketch's **Flavour**: the selected board's Arduino IDE options (the Tools
  menu: PSRAM, Partition Scheme, CPU Frequency, USB CDC On Boot, Core Debug Level, Upload Speed...), each with its
  ID, its current option, its default and every option's ID. MCU Flasher keeps them with the sketch, Lite uses the
  same, and the next Compile builds with them. `mcu-flasher flavour MENU=OPTION ...` sets options, by ID or by the
  names it printed (`mcu-flasher flavour PSRAM=opi PartitionScheme=huge_app`; `MENU=default` puts one back), and
  `mcu-flasher flavour default` puts every option back. Read it before choosing a fix that depends on the board's
  options (PSRAM not found, the sketch too big for its partition, no Serial output over native USB). Change an
  option when the user asks for it, or when their request needs it: say which option and why, then Compile. The
  user sees each change and can undo it with **Flavour > Restore to default**. Options cannot change while a
  Compile or Upload runs, and MicroPython sketches have none.
- `mcu-flasher wait` waits for the press that is still running and prints its outcome.

Exit status: 0 succeeded; 1 failed or the user stopped it; 2 MCU Flasher did not press the button and the
command printed why (no board or port selected, another action or a Resources download running, or AI edits
the user has not reviewed yet); 3 MCU Flasher did not answer (closed, or another sketch is open).

- A board's first build can take several minutes. Give the command up to 10 minutes. If your tool stops it
  sooner, the action goes on in MCU Flasher: run `mcu-flasher wait` for its outcome.
- One action runs at a time. Never press again while one runs; wait for it instead.
- When AI edits wait for the user's review, Compile and Upload wait too. Ask the user to accept or decline them
  in the editor, or to turn on Settings > AI Assistant > Auto Mode, then press again.
- After a failed Compile or Upload, fix the source from the printed diagnostics or `{_BUILD_LOG}`, then press
  again. After an Upload, read what the board prints in `{_SERIAL_LOG}` (`serial-monitor-output`)."""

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

{_language_sections(micropython, _ARDUINO_TARGET, _MICROPYTHON_TARGET)}

Record the chosen wiring as wiring comments (`sketch-schematic`), so the **Schematic** tab draws it."""

    html = f"""# Web pages for ESP boards and HTML Preview

MCU Flasher's **HTML Preview** tab has two modes. **Preview** renders the sketch's web page offline, before any
upload. **View** opens the running board's page by its IP address. Use a board with Wi-Fi (ESP32 family,
ESP8266, Arduino UNO R4 WiFi, Raspberry Pi Pico W) and check it with `mcu-sketch-target`.

## Every web page goes in the Web Bundle

When the user asks for a web page, web server, dashboard or Wi-Fi control page, build it in the sketch's **Web
Bundle**: `data/index.html`, `data/style.css` and `data/app.js`. While `data/index.html` does not exist, first
run `mcu-flasher web-bundle` (`mcu-flasher-buttons`): MCU Flasher creates the three files from its template, an
animated welcome page, and opens them in the editor. Then write the user's page in them, in its place.

- Never put the page's HTML, CSS or JavaScript in the `.ino`, a header, a `.cpp` or a `.py` file: no `PROGMEM` or
  raw-string pages and no HTML in `server.send(...)`. Sketch code only serves the files in `data/` and answers the
  page's requests, such as the routes that read sensors or switch GPIO pins.
- Keep every file the page uses directly in `data/` (more pages too, such as `settings.html`) and link them with
  relative URLs. Upload writes `data/` to the board after the firmware: an ESP32's or ESP8266's LittleFS for
  Standard Arduino, the board's `/data` folder for MicroPython.

## Make a page that works in Preview and on the board

- Preview shows each `.html` file in `data/` with the stylesheets and scripts it links from `data/` put inline
  (`<link rel="stylesheet" href="style.css">`, `<script src="app.js"></script>`), unsaved editor text included.
  It loads nothing else: CDN scripts, stylesheets, fonts and images never load, and a board in access-point mode
  has no internet either. Use inline SVG or `data:` images.
- Preview also blocks `fetch`, XHR, WebSocket, EventSource, form submission, iframes and workers. Draw the
  complete layout with placeholder values first. Then load live values with `fetch` from relative URLs such as
  `/api/state`, send actions with `fetch(..., {{method: "POST"}})`, and catch failures, so Preview shows the whole
  page and the board fills it in.
- Keep the bundle small (tens of KiB) and usable on a phone.

{_language_sections(micropython, _ARDUINO_HTML, _MICROPYTHON_HTML)}

## Open the running page

- Never invent Wi-Fi credentials. Use clearly named placeholders the user fills in, such as `WIFI_SSID` and
  `WIFI_PASSWORD`, and keep them out of the page.
- Print the page address once Wi-Fi is up (see the example above; in access-point mode it is usually
  `http://192.168.4.1`). Clicking a private-network address in **Serial Monitor** opens it in **HTML Preview** ›
  **View**. The user can also type the IP address there. Selecting a Wi-Fi (OTA) board's port opens its page in
  **View** at once, even when the open sketch (a Ghost Sketch, for example) has no HTML; **Preview** then stays
  grayed out.
- **View** keeps the board's page loaded, and running its own refreshes, while the user switches to **Preview**
  or to another workbench tab; only a new address replaces it.
- Check the page in **Preview** after each edit. The user then runs **Compile** and **Upload**. For a board away
  from the computer, `wifi-ota` covers uploading to it and reading its logs over Wi-Fi."""

    schematic = f"""# Schematic from wiring comments

MCU Flasher's **Schematic** tab draws this sketch's circuit for the board selected in **Controls**. It lists every
GPIO the code uses (`pinMode`, `digitalWrite`, `analogRead`, `ledcAttach`, `attachInterrupt`, `gpio_*` calls and
pins given to objects such as `Servo`, `DHT`, `Adafruit_NeoPixel`, `OneWire` or `Wire.begin`). Parts and their
terminals come only from **wiring comments**: when you write or change hardware code, give every pin a part uses
a wiring comment, and keep it in step with the code.

## Wiring comment format

{_language_sections(micropython, _ARDUINO_WIRING, _MICROPYTHON_WIRING)}

The tag is `<start-%TYPE%MODE%OPTION#value%-end>`, with any number of options:

- `TYPE` names the part (see the list below). Spaces and hyphens become `_`. An unknown type is drawn as a module.
- `MODE` matches the code: `INPUT`, `INPUT_PULLUP`, `INPUT_PULLDOWN`, `ANALOG` (or `ANALOG_INPUT`), `OUTPUT`,
  `OUTPUT_OPEN_DRAIN`, `PWM`, or `INOUT` (or `BIDIRECTIONAL`) for data lines.
- Each option at most once:
  - `ID#name` joins several pins into one part (default: the pin's name). Give every pin of one module the same ID.
  - `PIN#label` names the part's terminal on this wire, such as `SDA`, `SCL`, `DATA`, `SS`, `D/C` or `IN1`.
    Defaults: LED `A`, buzzer `+`, button `NO`, switch `COM`, servo `PWM`, potentiometer `WIPER`, else from the mode.
  - `GND#label` names its ground terminal, or `GND#NONE` when it has none. Defaults: LED `K`, buzzer `-`,
    button `COM`, otherwise `GND`. Passive parts have none.
  - `GROUP#name` overrides the type's group: `MODULE`, `SENSOR`, `CONTROL`, `OUTPUT`, `DISPLAY`, `DRIVER`, `BUS`
    or `PASSIVE`.
  - `RESISTOR#ohms` draws a series resistor: `220`, `1k`, `4.7k` or `1M`.
- The declaration stands alone on its line, and its value is a GPIO number or a pin name such as `A0`. Use that
  constant in the code, so the drawing and the code agree.

## Part types

- Output: `LED`, `RGB_LED`, `IR_LED`, `LED_STRIP`, `NEOPIXEL`, `BUZZER`, `ACTIVE_BUZZER`, `PASSIVE_BUZZER`, `SPEAKER`
- Sensor: `DHT11`, `DHT22`, `BMP280`, `BME280`, `AHT20`, `DS18B20`, `MPU6050`, `LDR`, `PIR`, `HC_SR04`,
  `THERMISTOR`, `HALL`, `SOIL_MOISTURE`, `WATER_LEVEL_SENSOR`, `RAIN_SENSOR`, `SOUND_SENSOR`, `MICROPHONE`, `HX711`,
  `GPS`, `IR_RECEIVER`, `GAS_SENSOR`, `SENSOR`
- Control: `BUTTON`, `SWITCH`, `DIP_SWITCH`, `TWO_WAY_SWITCH`, `ROTARY_ENCODER`, `POTENTIOMETER`, `JOYSTICK`, `KEYPAD`
- Display: `LCD`, `LCD_I2C`, `LCD1602`, `OLED`, `SSD1306`, `TFT`, `ILI9341`, `TM1637`, `7SEGMENT`
- Driver: `SERVO`, `RELAY`, `RELAY_MODULE`, `MOTOR_DRIVER`, `L298N`, `STEPPER_DRIVER`, `A4988`, `DRV8825`,
  `TRANSISTOR`, `NPN`, `PNP`, `MOSFET`
- Module: `MFRC522`, `NFC`, `SD_CARD`, `RTC`, `DS3231`, `NRF24L01`, `LORA`, `PCF8574`, `MCP23017`, `MODULE`
- Bus: `I2C`, `SPI`, `UART`, `ONEWIRE`, `CAN`, `RS485`
- Passive: `RESISTOR`, `CAPACITOR`, `DIODE`, `ZENER_DIODE`, `SCHOTTKY_DIODE`, `PHOTODIODE`, `INDUCTOR`, `FUSE`

## Check the drawing and the circuit

- The Schematic lists a malformed comment with its file, line and fix, for example "End the wiring comment with
  %-end>". Fix those before answering.
- Documented headers exist for Arduino Uno R3, Uno R4 Minima, Uno R4 WiFi, DOIT ESP32 DEVKIT V1,
  ESP32-DevKitC V4, ESP32-S3-DevKitC-1, ESP32-C3-DevKitM-1 and ESP32-C6-DevKitC-1. Other boards are drawn as
  logical GPIO pads, so tell the user to check physical positions on the board's pinout. **Ground sockets**
  chooses the board GND each part uses, and **Save diagram** writes a PNG to `Pictures/MCU Flasher Snapshots`.
- Wiring comments carry signal and ground only. In your reply, state each part's supply (3V3 or 5V). Flag LEDs
  without a series resistor, 5 V signals into 3.3 V GPIO (use a level shifter or divider), and motors, servos or
  relays powered from a GPIO or the board's regulator (use a driver and a separate supply with a common ground).
  Also flag missing I2C pull-ups and any pin `mcu-sketch-target` rules out."""

    serial = f"""# Serial Monitor output

## Port, rate and program output

{_language_sections(micropython, _ARDUINO_SERIAL, _MICROPYTHON_SERIAL)}

## Monitor behavior

{_MONITORS_ITEM}
- Check the current monitor rate in the GUI or read `{_STATE}` for `hardware.baud_rate`. The Send control
  adds the selected line ending. Handle that ending in the sketch and keep the main loop responsive.
- An ESP8266 prints a startup message at 74880 baud at every reset, whatever rate the sketch uses. The monitor
  shows `[ESP8266 startup message skipped: ...]` in its place: no fault, and no reason to change the sketch's
  rate. The user reads that message, with its reset cause, by choosing 74880 in the monitor.
- The monitor adds timestamps when enabled. `ESC[2J` clears the display when its ANSI clear option is enabled.
- Use ANSI SGR for color when requested. End colored output with `ESC[0m` so the next line starts plain.

| SGR codes | Meaning |
|---|---|
| 0 | Reset formatting |
| 30-37, 90-97 | Normal and bright text |
| 40-47, 100-107 | Normal and bright backgrounds |
| 39, 49 | Default text or background |
| 38;5;n / 48;5;n, 38;2;r;g;b / 48;2;r;g;b | 256-color and truecolor text or background |

## Separate logs with log names

Put each message between two copies of its log's tag, `<LOGS#Name>message<LOGS#Name>`, to file it under that
log: 1-24 letters, digits, `_` or `-`, such as `<LOGS#Setup>` for start-up and status messages and
`<LOGS#Sensors>` for readings. The tags never show.

- The monitor's **Logs** list, beside the baud rate over USB and in its place on a Wi-Fi board's port (an Arduino
  sketch's port 5000, or a MicroPython board's WebREPL; see `wifi-ota`), names each log written in the sketch's
  root sources and any the board prints. It shows **ALL**, each message marked `[Name]`, or one log without
  the marks.
- A message ends at its closing tag and takes its own line; the line break printed right after the closing tag
  belongs to it. Without a closing tag a message ends with its line, so wrap each line of a longer report. Text
  outside the tags shows only in **ALL**.
- A global log puts its name between `!` marks, `<LOGS#!Status!>Battery low<LOGS#!Status!>`: every log's view
  shows its messages, marked `[Status]`, so warnings and state changes stay in sight whichever log the user
  watches. Keep global logs few and their messages short, or every view fills with them.
- A serial port has one baud rate. Never split output across two rates, such as 9600 for setup and 115200 for
  sensors: the monitor reads one rate and the other arrives as garbage. Use log names instead.
  `<LOGS@9600#Setup>` reads as `<LOGS#Setup>`; its number has no effect.
- Write each tag literally in the source, in the string or in a macro, so the **Logs** list finds it before the
  board prints it."""

    wifi = f"""# Wi-Fi boards: upload, monitor and command them without a cable

Use this when a board runs away from the computer, for example on its own power supply, and the user wants to
update it, read its status or logs, or send it commands. A board on its USB cable needs none of this: see
`serial-monitor-output`.

{_OTA_PASSWORD}

{_language_sections(micropython, _ARDUINO_WIFI, _MICROPYTHON_WIFI)}"""
    return {
        "sketch-workflow": _skill("sketch-workflow", "Edit a root MCU Flasher sketch and use its live target, build logs and AI Changes history; start here for any firmware task or a failed Compile or Upload.", workflow),
        "mcu-flasher-buttons": _skill("mcu-flasher-buttons", "Press MCU Flasher's Clean, Compile and Upload buttons with the mcu-flasher command, so the user watches the build or upload in the Build Console, add the sketch's Web Bundle (data/ web page files), install an Arduino library the user asks for, and read or change the sketch's Flavour (the board's Arduino IDE options such as PSRAM or Partition Scheme); use it whenever the sketch needs a compile, an upload, a clean, a new web page, a library or a board option, instead of running PlatformIO, arduino-cli, esptool, mpy-cross or mpremote yourself or editing platformio.ini.", buttons),
        "mcu-sketch-target": _skill("mcu-sketch-target", "Resolve the selected MCU, framework and serial transport before choosing GPIO, libraries or wiring for this sketch.", target),
        "serial-monitor-output": _skill("serial-monitor-output", "Write and troubleshoot sketch output in MCU Flasher Serial Monitor, including baud, line endings, ANSI colors and <LOGS#Name> log names.", serial),
        "wifi-ota": _skill("wifi-ota", "Upload to an ESP32 or ESP8266 over Wi-Fi (ArduinoOTA, or WebREPL for MicroPython), always with an upload password, read its logs and send it commands from Serial Monitor over Wi-Fi, and split its output into <LOGS#Name> logs; use when a board runs away from the computer, such as on its own power supply.", wifi),
        "html-preview": _skill("html-preview", "Write an ESP web page (web server, dashboard, Wi-Fi control page) in the sketch's Web Bundle (data/index.html, style.css, app.js), never in the .ino, a header or a .cpp; HTML Preview shows it before upload, the board serves it, and View opens the running page.", html),
        "sketch-schematic": _skill("sketch-schematic", "Add wiring comments to pin declarations so MCU Flasher's Schematic tab draws the circuit; use whenever a sketch adds or changes LEDs, buttons, sensors, displays, motors or other wiring.", schematic),
    }


_ARDUINO_TARGET = """- Match the selected exact target and its declared `hardware.framework`. Check that each Arduino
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
  leave them out), and headers only another core ships, such as `SoftwareSerial.h` on ESP32, with what to use."""

_MICROPYTHON_TARGET = """- For sketch upload, select the MicroPython board and the REPL port in **Controls**. The state's `fqbn` is
  the board's firmware ID (such as `ESP32_GENERIC_S3`). Upload writes MicroPython firmware first when the board
  runs something else; check that the on-device modules the sketch imports exist in that firmware.
- Choose device APIs for the chip and MicroPython port. Preserve the REPL and the console UART for upload
  and troubleshooting when adding a peripheral UART."""

_ARDUINO_HTML = """### Standard Arduino: serve data/ and control the hardware

The sketch serves the Web Bundle from LittleFS and adds one route for each thing the page reads or controls:

```cpp
#include <WiFi.h>
#include <WebServer.h>
#include <LittleFS.h>

WebServer server(80);
const int LED_PIN = 2;  // <start-%LED%OUTPUT%RESISTOR#220%-end>

void sendLed() { server.send(200, "text/plain", digitalRead(LED_PIN) ? "on" : "off"); }

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  LittleFS.begin(true);  // Upload writes data/ here after the firmware.
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) delay(250);
  server.on("/api/led", HTTP_GET, sendLed);
  server.on("/api/led", HTTP_POST, [] { digitalWrite(LED_PIN, !digitalRead(LED_PIN)); sendLed(); });
  server.on("/", HTTP_GET, [] {
    File page = LittleFS.open("/index.html", "r");
    server.streamFile(page, "text/html");
    page.close();
  });
  server.serveStatic("/", LittleFS, "/");  // style.css, app.js and every other file in data/
  server.begin();
  Serial.print("http://");
  Serial.println(WiFi.localIP());
}

void loop() { server.handleClient(); }
```

- `/api/led`, answered with `on` or `off`, is the route the template's `data/app.js` calls. Keep the page's
  requests and the sketch's routes in step, and read or switch the hardware only in those routes.
- Call `server.handleClient()` often: no long `delay()` in `loop()`. On ESP8266 use `<ESP8266WiFi.h>` and
  `<ESP8266WebServer.h>` (`ESP8266WebServer server(80);`) and `LittleFS.begin()`. Keep a web server library the
  sketch already uses; ESPAsyncWebServer serves the bundle with
  `server.serveStatic("/", LittleFS, "/").setDefaultFile("index.html");`.
- MCU Flasher writes `data/` only to an ESP32 or ESP8266. Only another Wi-Fi board (Arduino UNO R4 WiFi,
  Raspberry Pi Pico W) keeps its page in the sketch: one raw string in `src/h/web_page.h`, such as
  `const char INDEX_HTML[] PROGMEM = R"rawliteral(<!doctype html>...)rawliteral";`, which Preview lists as
  `INDEX_HTML`."""

_MICROPYTHON_HTML = """### MicroPython: serve /data and control the hardware

Upload copies `data/` to the board's `/data` folder. `main.py` (or a module it imports) serves those files and
answers the page's requests:

```python
import socket
from machine import Pin

led = Pin(2, Pin.OUT)
TYPES = {"html": "text/html", "css": "text/css", "js": "application/javascript", "json": "application/json"}


def answer(client):
    method, path = client.recv(1024).decode().split(" ")[:2]
    if path == "/api/led":
        if method == "POST":
            led.value(not led.value())
        client.send("HTTP/1.0 200 OK\\r\\nContent-Type: text/plain\\r\\n\\r\\n" + ("on" if led.value() else "off"))
        return
    name = "/data/index.html" if path == "/" else "/data" + path
    if ".." in path:  # Never a file outside /data, such as main.py.
        raise OSError("refused")
    with open(name, "rb") as page:
        client.send("HTTP/1.0 200 OK\\r\\nContent-Type: %s\\r\\n\\r\\n" % TYPES.get(name.rsplit(".", 1)[-1], "text/plain"))
        chunk = page.read(1024)
        while chunk:
            client.send(chunk)
            chunk = page.read(1024)
```

- Accept each client from a `socket` bound to port 80 (or use a web framework already on the board), call
  `answer(client)`, send `HTTP/1.0 404 Not Found` when it raises `OSError`, and close each client socket.
- `/api/led`, answered with `on` or `off`, is the route the template's `data/app.js` calls. Keep the page's
  requests and the sketch's routes in step, and read or switch the hardware only in those routes.
- Print the address after `network.WLAN(network.STA_IF)` connects: `print("http://" + wlan.ifconfig()[0])`."""

_ARDUINO_WIRING = """Put the tag in a `//` comment after a `#define` or `const` pin declaration:

```cpp
#define LED_PIN 21        // <start-%LED%OUTPUT%RESISTOR#220%-end>
#define BUTTON_PIN 18     // <start-%BUTTON%INPUT_PULLUP%-end>
#define DHT_PIN 4         // <start-%DHT22%INOUT%PIN#DATA%-end>
const int SERVO_PIN = 19; // <start-%SERVO%PWM%-end>
#define OLED_SDA 16       // <start-%OLED%INOUT%ID#screen%PIN#SDA%-end>
#define OLED_SCL 17       // <start-%OLED%OUTPUT%ID#screen%PIN#SCL%-end>
```"""

_MICROPYTHON_WIRING = """Put the tag in a `#` comment after a pin assignment:

```python
LED_PIN = 21     # <start-%LED%OUTPUT%RESISTOR#220%-end>
BUTTON_PIN = 18  # <start-%BUTTON%INPUT_PULLUP%-end>
OLED_SDA = 16    # <start-%OLED%INOUT%ID#screen%PIN#SDA%-end>
OLED_SCL = 17    # <start-%OLED%OUTPUT%ID#screen%PIN#SCL%-end>
```"""

_ARDUINO_SERIAL = f"""- Use `Serial.begin(rate)` and `Serial.print()` or `Serial.println()` in Standard Arduino. After a successful
  upload, MCU Flasher follows the sketch's detected baud. Keep the rate explicit. The monitor supports
  {', '.join(map(str, ARDUINO_IDE_BAUD_RATES))}.
- On AVR, use `F("message")` for fixed diagnostic text when SRAM is limited.
- Log names (see the last section): `Serial.println("<LOGS#Setup>Wi-Fi connected<LOGS#Setup>");`, or with
  `#define LOG_SENSORS "<LOGS#Sensors>"`, `Serial.print(LOG_SENSORS); Serial.print(celsius, 1);
  Serial.println(LOG_SENSORS);`. A global log, which every log shows:
  `Serial.println("<LOGS#!Status!>Battery low<LOGS#!Status!>");`.
- On a Wi-Fi (OTA) board's IP address (`hardware.transport` is `wifi_ota`) the monitor connects to TCP port
  5000 on the board, with no baud rate. The sketch must serve that port: see `wifi-ota`.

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
- Log names (see the last section): `print("<LOGS#Sensors>T=%.1f C<LOGS#Sensors>" % celsius)`, and a global
  log, which every log shows: `print("<LOGS#!Status!>Battery low<LOGS#!Status!>")`. One helper keeps every
  message tagged:

```python
def log(name, *parts):
    tag = "<LOGS#%s>" % name
    print(tag + " ".join(str(part) for part in parts) + tag)

log("Setup", "Wi-Fi connected", wlan.ifconfig()[0])
log("Sensors", "T=%.1f C" % celsius)
log("!Status!", "Battery low")  # A global log: every log's view shows it
print("\x1b[32mReady\x1b[0m")  # ANSI color
```

- **Send** types a line into the board's console. Over USB and over WebREPL alike it arrives on `sys.stdin`; read
  it without stopping the main loop:

```python
import select, sys

_poll = select.poll()
_poll.register(sys.stdin, select.POLLIN)

def read_command():  # A line from Serial Monitor's Send, or None at once
    return sys.stdin.readline().strip() if _poll.poll(0) else None
```

- Upload stops the running sketch with Ctrl-C, over USB and over WebREPL. Keep it interruptible: never call
  `micropython.kbd_intr(-1)`, never catch `KeyboardInterrupt` (a bare `except:` or `except BaseException:`
  does), sleep in `time.sleep_ms()` steps of 100 ms or less, and give blocking socket calls a timeout
  (`sock.settimeout(0.05)`). A sketch that ignores Ctrl-C looks like a board without MicroPython: Upload then
  writes the firmware again over USB."""

_OTA_PASSWORD = """**A Wi-Fi (OTA) sketch always has an upload password, in both languages.** Whenever a sketch takes
uploads over Wi-Fi, give it one: `ArduinoOTA.setPassword()` in an Arduino sketch, `webrepl.start(password=...)`
or a `webrepl_cfg.py` with `PASS = "..."` in a MicroPython sketch. Without one, anyone on the network can replace
the firmware, and MicroPython does not start WebREPL at all. Never invent it: leave a placeholder the user fills
in, and keep the same password in every later sketch, because MCU Flasher saves it for that board after the
first upload and asks again only when the board refuses it."""


_ARDUINO_WIFI = r"""**What the board needs, uploaded once over USB**

- An ESP32-family or ESP8266 board with an Arduino sketch. Use the board core's own `WiFi.h` (`ESP8266WiFi.h` on
  ESP8266) and `ArduinoOTA.h`: a downloaded ArduinoOTA 1.x or WiFiEspAT library shadows them and breaks the build.
- Join the user's 2.4 GHz network in `setup()`. Never invent credentials: leave placeholders the user fills in.
- Call `ArduinoOTA.setHostname()` and `ArduinoOTA.setPassword()` (always: see the password rule above), then
  `ArduinoOTA.begin()` once Wi-Fi is up and `ArduinoOTA.handle()` on every `loop()` pass. Keep the loop free of
  long `delay()` calls: time work with `millis()`.
- Keep a partition scheme with two app slots (the default ones have them). "Huge APP / No OTA" cannot take a
  Wi-Fi upload.
- Every later sketch must keep the same network, its password and ArduinoOTA. MCU Flasher warns before a Wi-Fi
  upload that would drop them; without them the next upload needs the USB cable again.

**Upload and monitor over Wi-Fi**

- A board running ArduinoOTA announces itself on the network. In **Controls** its port reads
  "<name> (Wi-Fi OTA)" with its IP address. Select it and **Upload** sends the firmware over Wi-Fi; MCU Flasher
  asks for the OTA password when the board has one. **Reset** needs the USB port.
- With that port selected, **Serial Monitor** connects to TCP port 5000 on the board instead of a serial port,
  with no baud rate and no reset lines. **Send** writes the typed line with the selected line ending. The monitor
  reconnects every few seconds after the board restarts or drops off Wi-Fi.
- The board answers there only if its sketch serves port 5000. So for "how do I see the status of a board that
  now runs on its own power supply?": add the server below and upload it once (over USB, or over Wi-Fi if the
  running sketch already has ArduinoOTA). Then select the board's Wi-Fi port in **Serial Monitor**, connect,
  and send `STATUS`.

**Serve Serial Monitor on port 5000**

- One `WiFiServer` on port 5000 and one client. A new connection replaces the old one, so a stale socket never
  locks the user out.
- Print every log line through one `Print` class that writes to `Serial` and to the client, so USB and Wi-Fi
  show the same output. Keep the last few dozen lines in RAM and replay them to a new connection, so start-up
  messages show without a reset.
- Read commands from `Serial` and from the client up to `'\n'`, ignore `'\r'`, bound the length, trim, and
  compare without case. Answer every command with one message that starts with `OK` or `ERR`. Offer `HELP`, and a
  `STATUS` that reports uptime, IP address, signal strength, free heap and the sketch's own readings.
- Port 5000 and the board's web page have no password: anyone on that network can send commands. Say so, and
  keep commands that move hardware or change settings behind a check the user chooses.
- A client that stops reading can hold up a write. In a long-running sketch, skip lines while the socket is not
  writable instead of waiting.

```cpp
#include <WiFi.h>         // ESP8266: <ESP8266WiFi.h>
#include <ArduinoOTA.h>

#define LOG_SETUP "<LOGS#Setup>"         // a message goes between two copies of its log's tag
#define LOG_SENSORS "<LOGS#Sensors>"
#define LOG_STATUS "<LOGS#!Status!>"     // a global log: every log's view shows its messages
const char *WIFI_SSID = "your-network";      // the user fills in both
const char *WIFI_PASSWORD = "your-password";
const char *OTA_PASSWORD = "your-ota-password";  // Wi-Fi uploads ask for it: the user sets it
const uint8_t KEPT = 32;                     // recent lines replayed to a new monitor

WiFiServer monitorServer(5000);              // MCU Flasher's Wi-Fi Serial Monitor connects here
WiFiClient monitorClient;
String recent[KEPT];
uint8_t nextLine = 0;
String serialCommand, wifiCommand;

// Prints to USB Serial and, a line at a time, to the Wi-Fi monitor.
class MonitorLog : public Print {
 public:
  size_t write(uint8_t c) override {
    Serial.write(c);
    if (c == '\n') {
      if (monitorClient.connected()) monitorClient.println(line);
      recent[nextLine] = line;
      nextLine = (nextLine + 1) % KEPT;
      line = "";
    } else if (c != '\r' && line.length() < 160) {
      line += (char)c;
    }
    return 1;
  }
  using Print::write;

 private:
  String line;
} logOut;

// A new connection replaces the old one and first receives the recent log.
void acceptMonitor() {
  WiFiClient incoming = monitorServer.accept();
  if (!incoming) return;
  monitorClient.stop();
  monitorClient = incoming;
  for (uint8_t i = 0; i < KEPT; i++) {
    const String &old = recent[(nextLine + i) % KEPT];
    if (old.length()) monitorClient.println(old);
  }
}

// One command per line; every reply starts with OK or ERR.
void runCommand(String command) {
  command.trim();
  command.toUpperCase();
  if (command == "STATUS") {
    logOut.printf(LOG_SETUP "OK up %lu s, IP %s, signal %d dBm, free heap %u bytes" LOG_SETUP "\n",
                  (unsigned long)(millis() / 1000), WiFi.localIP().toString().c_str(), (int)WiFi.RSSI(),
                  (unsigned)ESP.getFreeHeap());
  } else if (command == "HELP") {
    logOut.println(LOG_SETUP "OK commands: STATUS, HELP" LOG_SETUP);
  } else if (command.length()) {
    logOut.printf(LOG_SETUP "ERR unknown command %s" LOG_SETUP "\n", command.c_str());
  }
}

void readCommands(Stream &in, String &pending) {
  while (in.available() > 0) {
    char c = in.read();
    if (c == '\n') {
      runCommand(pending);
      pending = "";
    } else if (c != '\r' && pending.length() < 80) {
      pending += c;
    }
  }
}

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);      // rejoins by itself after a drop
  ArduinoOTA.setHostname("garden-sensor");
  ArduinoOTA.setPassword(OTA_PASSWORD);      // every Wi-Fi upload needs it
  logOut.println(LOG_SETUP "Joining Wi-Fi" LOG_SETUP);
}

void loop() {
  static bool online = false, linked = false;
  if (linked != (WiFi.status() == WL_CONNECTED)) {  // Wi-Fi changes stay in sight in every log
    linked = !linked;
    logOut.print(linked ? LOG_STATUS "Wi-Fi up at " : LOG_STATUS "Wi-Fi lost, rejoining");
    if (linked) logOut.print(WiFi.localIP());
    logOut.println(LOG_STATUS);
  }
  if (!online && linked) {                         // start the network services once Wi-Fi is up
    online = true;
    ArduinoOTA.begin();
    monitorServer.begin();
  }
  if (online) {
    ArduinoOTA.handle();                           // often, so a Wi-Fi upload is answered
    acceptMonitor();
    readCommands(monitorClient, wifiCommand);
  }
  readCommands(Serial, serialCommand);
  static uint32_t lastReading = 0;
  if (millis() - lastReading >= 2000) {            // a timer, never a long delay()
    lastReading = millis();
    logOut.printf(LOG_SENSORS "signal %d dBm" LOG_SENSORS "\n", (int)WiFi.RSSI());  // the sketch's readings here
  }
}
```

**Separate logs instead of baud rates**

A Wi-Fi monitor has no baud rate, and a serial port has only one. To keep setup and status apart from sensor
readings, put each message between two copies of its log's tag, as `LOG_SETUP` and `LOG_SENSORS` do above. The
monitor's **Logs** list, in place of the baud rate on the board's Wi-Fi port and beside it over USB, shows
**ALL**, each message after its name as `[Sensors] signal -61 dBm`, or one log at a time, named from the
tags written in the sketch. `LOG_STATUS` is a global log, `<LOGS#!Status!>`: whichever log the user watches, its
Wi-Fi changes show there too. The rules are in `serial-monitor-output`."""

_MICROPYTHON_WIFI = """A MicroPython board uploads and prints over Wi-Fi through MicroPython's own WebREPL (TCP port 8266).

**What the board needs, uploaded once over USB:** a Wi-Fi connection and its printed address. A sketch without a
`boot.py` (and without `webrepl` in its files) gets MCU Flasher's own `boot.py`, which starts WebREPL with a password
MCU Flasher keeps: `main.py` then only joins Wi-Fi and prints its address. A sketch with its own `boot.py` starts
WebREPL there; joining Wi-Fi in `boot.py` too keeps the board reachable whatever `main.py` does:

```python
import network, time, webrepl

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect("SSID", "Wi-Fi password")
for _ in range(100):  # Up to 10 s
    if wlan.isconnected():
        break
    time.sleep_ms(100)
webrepl.start(password="your-pass")  # the user sets it: 4 to 9 characters
```

- The port list shows the board as **MicroPython board (Wi-Fi WebREPL)** without a cable: MCU Flasher and MCU
  Lite sweep this computer's private /24 networks for port 8266 (`webrepl.find_on_lan`: two networks at most,
  32 probes at a time; MCU Flasher's port monitor sweeps at most once a minute and asks remembered boards on
  every pass), and a printed address
  (`webrepl.start` prints `WebREPL server started on http://<address>:8266/`) or a remembered board also counts;
  select it and Upload. MCU Flasher tries the password it saved for that board, then the one the sketch's
  files set, then its own `boot.py` password, and asks only when the board refuses them all; the one that works
  is kept in the computer's credential store.
- MCU Flasher's `boot.py` password belongs to one computer. For Wi-Fi uploads from several computers, give the
  sketch a `webrepl_cfg.py` with `PASS = "..."` (4 to 9 characters): every computer's `boot.py` then uses it.
- **How MCU Flasher talks to the board over Wi-Fi:** one TCP connection to WebREPL on port 8266 carries the
  upload, Serial Monitor's output and **Send**. WebREPL joins the board's console, so whatever the sketch prints
  reaches the monitor, and each line typed in **Send** arrives on the sketch's `sys.stdin`, exactly as over USB:
  the sketch needs no server of its own for this (`read_command()` in `serial-monitor-output`). Its own servers,
  such as a web page on port 80, use other ports, never 8266.
- With that port selected the monitor has no baud rate; its **Logs** list works as over USB (see `serial-monitor-output`).
  WebREPL serves one session at a time: while a browser's WebREPL page or another tool holds it, the board
  closes MCU Flasher's connection before asking for the password. MCU Flasher closes its own Serial Monitor
  before an upload; for anything else, close that session or press the board's Reset button.
- Upload stops the sketch with Ctrl-C over WebREPL as over USB: keep the main loop short and interruptible (see
  `serial-monitor-output`), or Wi-Fi uploads never get in. Over USB it repeats Ctrl-C and, if needed,
  restarts the board as esptool does (RTS on EN) to stop it while `boot.py` runs.
- Firmware flashing (**MicroPython Firmware**) always uses the USB port.
- Keep the Wi-Fi credentials and WebREPL password in `boot.py` (or a `secrets.py` it imports), never in printed
  output. A board whose `boot.py` joins Wi-Fi still answers when `main.py` crashes.
- A page the board serves opens in **HTML Preview** › **View** (see `html-preview`).
- Name its printed logs by wrapping each message, `print("<LOGS#Name>message<LOGS#Name>")`, or
  `<LOGS#!Name!>` for a global log every log shows (see `serial-monitor-output`); over USB each message shows as
  `[Name] message`."""
