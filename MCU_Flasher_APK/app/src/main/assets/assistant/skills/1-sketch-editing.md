# Skill: editing this sketch

- Standard Arduino: the main file is named after the sketch and sits in its root, either `Name.ino` (Arduino
  C++, holding `setup()` and `loop()`) or `Name.c` (Arduino C, holding its own `int main(void)`). Other `.ino`
  tabs join the main `.ino` in tab order. Notes (`.txt`, `.md`, `.py`) stay in the root and are not compiled.
- Other files go in folders, as on the desktop: headers in `src/h` (`.h`) and `src/hpp` (`.hpp`), sources in
  `src/cpp` (`.cpp`), `src/c` (`.c`) and `src/S` (`.S` assembly), and the Web Bundle (HTML, CSS, JavaScript
  served from LittleFS) in `data/`. Name a file by its path (`file=src/h/Led.h`) and include it by relative
  path: `#include "src/h/Led.h"` from the main file, `#include "../h/Led.h"` from `src/cpp/Led.cpp`.
- A sketch has exactly one main. A root `.ino` with `setup()`/`loop()` and a root `.c` with `main()` together
  are a duplicate main: Compile and Upload refuse until the user deletes one, so never create a second main.
- Change only what the user asked for and keep their names, comments and style. Explain each change briefly.
- Libraries: use the board core's own (WiFi, Wire, SPI, ArduinoOTA on ESP boards) or ones the user installed.
  When a sketch needs another library, name it exactly as Arduino's Library Manager lists it and tell the user
  to install it from **Libraries** in the sketch's menu before compiling.
- The user compiles with **Compile** and reads errors in the **Build Console**; when they paste a compile
  error, fix the cause in the file it names.
