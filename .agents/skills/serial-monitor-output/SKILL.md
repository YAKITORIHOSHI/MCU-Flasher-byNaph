---
name: serial-monitor-output
description: "Write and troubleshoot sketch output in MCU Flasher Serial Monitor, including baud, line endings, ANSI colors and <LOGS#Name> log names."
---

# Serial Monitor output

## Port, rate and program output

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

- Use `Serial.begin(rate)` and `Serial.print()` or `Serial.println()` in Standard Arduino. After a successful
  upload, MCU Flasher follows the sketch's detected baud. Keep the rate explicit. The monitor supports
  300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, 921600, 1000000, 2000000.
- On AVR, use `F("message")` for fixed diagnostic text when SRAM is limited.
- Log names (see the last section): `Serial.println("<LOGS#Setup>Wi-Fi connected<LOGS#Setup>");`, or with
  `#define LOG_SENSORS "<LOGS#Sensors>"`, `Serial.print(LOG_SENSORS); Serial.print(celsius, 1);
  Serial.println(LOG_SENSORS);`. A global log, which every log shows:
  `Serial.println("<LOGS#!Status!>Battery low<LOGS#!Status!>");`.
- On a Wi-Fi (OTA) board's IP address (`hardware.transport` is `wifi_ota`) the monitor connects to TCP port
  5000 on the board, with no baud rate. The sketch must serve that port: see `wifi-ota`.

```cpp
inline void ansiSet(Print &out, uint8_t fg, uint8_t bg) {
  out.print("\033["); out.print(fg); out.print(';'); out.print(bg); out.print('m');
}
// ansiSet(Serial, 97, 44); Serial.print(F("Ready")); Serial.println("\033[0m");
```

### MicroPython

- Use `print()` for the board console. MCU Flasher opens the ESP32 MicroPython REPL for sketch upload at
  115200 baud and sets the monitor to that rate after a successful upload. A `machine.UART` used for a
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
  writes the firmware again over USB.

## Monitor behavior

- You may read what **Build Console** and **Serial Monitor** show, without asking: `.mcu_flasher_build_cache/build_console.log`
  and `.mcu_flasher_build_cache/serial_monitor.log` (read-only, newest output last). Each follows its monitor within about a second, holds its
  latest 256 KB, empties when the monitor is cleared and starts afresh when another sketch opens.
- Check the current monitor rate in the GUI or read `.mcu_flasher_build_cache/project_state.json` for `hardware.baud_rate`. The Send control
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
  board prints it.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
