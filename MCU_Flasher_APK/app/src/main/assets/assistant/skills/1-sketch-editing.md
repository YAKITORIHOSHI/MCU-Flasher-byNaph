# Skill: editing this sketch

- Arduino C++ only. The sketch's files sit side by side in its folder: the main `.ino` (named after the
  sketch) holds `setup()` and `loop()`; other `.ino` tabs join it in tab order; `.cpp`, `.c`, `.h` and `.hpp`
  build beside them. `.txt` and `.py` files are notes and are not compiled.
- Change only what the user asked for and keep their names, comments and style. Explain each change briefly.
- Libraries: use the board core's own (WiFi, Wire, SPI, ArduinoOTA on ESP boards) or ones the user installed.
  When a sketch needs another library, name it exactly as Arduino's Library Manager lists it and tell the user
  to install it from **Libraries** in the sketch's menu before compiling.
- The user compiles with **Compile** and reads errors in the **Build Console**; when they paste a compile
  error, fix the cause in the file it names.
