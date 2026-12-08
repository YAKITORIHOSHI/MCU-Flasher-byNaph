---
name: serial-monitor-output
description: "Write and troubleshoot sketch output in MCU Flasher Serial Monitor, including baud, line endings and ANSI colors."
---

# Serial Monitor output

## Port, rate and program output

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Arduino C++ or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Arduino C++

- Use `Serial.begin(rate)` and `Serial.print()` or `Serial.println()` in Arduino C++. After a successful
  upload, MCU Flasher follows the sketch's detected baud. Keep the rate explicit. The monitor supports
  300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, 921600, 1000000, 2000000.
- On AVR, use `F("message")` for fixed diagnostic text when SRAM is limited.
- On a Wi-Fi (OTA) board's IP address (`hardware.transport` is `wifi_ota`) the monitor connects to TCP port
  5000 on the board, with no baud rate. Run `WiFiServer server(5000)`, print to the connected client, and read
  each command up to `'\n'` and `trim()` it. The monitor reconnects after the board restarts.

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

```python
print("\x1b[32mReady\x1b[0m")
```

## Monitor behavior

- Check the current monitor rate in the GUI or read `.mcu_flasher_build_cache/project_state.json` for `hardware.baud_rate`. The Send control
  adds the selected line ending. Handle that ending in the sketch and keep the main loop responsive.
- The monitor adds timestamps when enabled. `ESC[2J` clears the display when its ANSI clear option is enabled.
- Use ANSI SGR for color when requested. End colored output with `ESC[0m` so the next line starts plain.

| SGR codes | Meaning |
|---|---|
| 0 | Reset formatting |
| 30-37, 90-97 | Normal and bright text |
| 40-47, 100-107 | Normal and bright backgrounds |
| 39, 49 | Default text or background |
| 38;5;n / 48;5;n, 38;2;r;g;b / 48;2;r;g;b | 256-color and truecolor text or background |

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
