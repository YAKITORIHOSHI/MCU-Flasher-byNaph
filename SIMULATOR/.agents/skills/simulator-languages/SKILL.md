---
name: simulator-languages
description: The languages of MCU Simulator's sketches. Arduino C++, plain C on the AVR boards, native micro:bit C++ (MicroBit.h, Lancaster's DAL) and MicroPython on the micro:bit and the ESP32 boards. Read before changing which code a board takes, or how one of these languages is built, started or shown.
---

# Languages

`gui/languages.py` holds the languages, and nothing about one is saved: a sketch's main file says it, as in MCU Flasher.

| Language | Main file | Boards | Built by |
| --- | --- | --- | --- |
| Arduino C++ | `NAME.ino` | all | Arduino CLI |
| Arduino C, which is plain C | `NAME.c` | Uno, ATtiny | Arduino CLI, beside an empty .ino |
| micro:bit C++ | `NAME.ino` or `.cpp` that includes `MicroBit.h` | micro:bit | Arduino CLI with the platform in `microbit_dal/platform` |
| MicroPython | `main.py` | ESP32 boards, micro:bit | nothing: firmware and files are put together |

- `gui/languages.py::language_of` reads it, `gui/uno_sketch.py::new_sketch` starts a sketch in it, and `gui/board_sketches.py::change_language` is what the menu beside the sketch's name does. Code that somebody wrote stays in the project, and the board gets a new sketch in the other language.
- **Plain C.** The core's `main` is in a library, so a sketch's own `main` takes its place and the timers stay as the reset left them. The build has the same options as Arduino's.
- **micro:bit C++.** The runtime of version 1 of the board is Lancaster University's DAL on ARM's mbed. `build-microbit.sh` compiles it once, because its sources take minutes, and `microbit_dal/platform` tells Arduino CLI how to link a sketch with it. `bootstrap.py::prepare_microbit` unpacks both from `prebuilt/microbit.zip`. Nordic's Bluetooth stack may not be shared, so `microbit_dal/stand-ins` answers for it.
- **MicroPython on the micro:bit** is the maker's own firmware, from the same file. `sim/arm/python_files.py` writes the sketch's files into its file system, as the Mu editor does.
- **MicroPython on an ESP32** is `prebuilt/micropython.zip`, built by `build-micropython.sh` with `esp32_link/micropython.c`, because the usual firmware has no way out of the emulator for WiFi, Bluetooth, I2C and SPI. `sim/micropython.py::build` puts the files behind it, `sim/esp_python.py::add_files`, and the board unpacks them at its first start with `micropython/inisetup.py`.
- An error in Python code shows in the Serial Monitor, as on a real board, because nothing looks at it before. `gui/panels.py::SerialPanel.set_python` gives that page Stop (Ctrl+C) and Restart (Ctrl+D).

## Checks

- `selftest/test_languages.py` for what a board takes and for changing it. With `--compile` it builds and runs every language of every board, from a new sketch to a blinking LED.
- `selftest/test_microbit.py` for the micro:bit's own runtime and its MicroPython, and `selftest/test_radio.py` for the numbers that the ESP32's MicroPython shares with the app.
