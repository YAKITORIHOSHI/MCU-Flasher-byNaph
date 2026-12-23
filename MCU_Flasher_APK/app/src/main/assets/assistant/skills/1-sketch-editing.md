# Skill: editing this sketch

- Sketch types: Arduino C++ (main `Name.ino` with `setup()` and `loop()`), Arduino C (main `Name.c` with its own
  `int main(void)`), PLC (main `Name.S` in AVR assembly with `.global main`) and MicroPython (main `main.py`;
  see its own skill). An Arduino or PLC main file is named after the sketch and sits in its root. Other `.ino`
  tabs join the main `.ino` in tab order. Notes (`.txt`, `.md`) stay in the root and are not compiled.
- The editor shows `.ino .h .hpp .c .cpp .S .html .css .js .txt .md` files, and a MicroPython sketch's `.py`
  files, as tabs. Other files, such as
  `.json` in `data/` and the app's own `AGENTS.md`, stay with the sketch but are not tabs, so you cannot read
  or edit them; never create or edit `AGENTS.md`.
- Other files go in folders, as on the desktop: headers in `src/h` (`.h`) and `src/hpp` (`.hpp`), sources in
  `src/cpp` (`.cpp`), `src/c` (`.c`) and `src/S` (`.S` assembly), and the Web Bundle (HTML, CSS, JavaScript
  served from LittleFS) in `data/`. Name a file by its path (`file=src/h/Led.h`) and include it by relative
  path: `#include "src/h/Led.h"` from the main file, `#include "../h/Led.h"` from `src/cpp/Led.cpp`.
- A sketch has exactly one main. A root `.ino` with `setup()`/`loop()` and a root `.c` with `main()` together
  are a duplicate main: Compile and Upload refuse until the user deletes one, so never create a second main.
- Change only what the user asked for and keep their names, comments and style. Explain each change briefly.
- Libraries: use the board core's own (WiFi, Wire, SPI, ArduinoOTA on ESP boards) or ones the user installed.
  When a sketch needs another library, name it exactly as Arduino's Library Manager lists it. If the user asks
  you to install or download it, add a block whose first line is ```library and that lists the exact names,
  one per line, optionally with a version (`ArduinoJson@7.2.0`) or as a header (`Adafruit_NeoPixel.h`); the
  app installs them with their dependencies after your reply, and suggests close names when one is not
  exact. Otherwise tell the user they
  can ask you to install it, or install it from **Libraries** in the sketch's menu, before compiling.
- The user compiles with **Compile** and reads errors in the **Build Console**; when they paste a compile
  error, fix the cause in the file it names.
