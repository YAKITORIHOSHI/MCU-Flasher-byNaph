---
name: simulator-sketch
description: Write, compile, upload and check the code of the boards in an MCU Simulator project, in Arduino C++, plain C, MicroPython or native micro:bit C++. Covers which sketch folder belongs to which board and which language a board takes, build errors, serial output, the MicroPython prompt and baud rates, links between two boards, and what the simulated boards cannot do.
---

# Code in a simulator project

## Which file is which

`{sim} sketch` lists the main files in `sketches/` and the board each one runs on. Every board has a folder of its own. Edit the
files directly. The window shows your change within a second.

The main file says which language a sketch is written in:

| Language | Main file | Boards | Word for `new` |
| --- | --- | --- | --- |
| Arduino C++ | `NAME.ino` | all | `arduino` |
| Arduino C, which is plain C with `avr/io.h` and `main()` | `NAME.c` | Uno, ATtiny | `c` |
| MicroPython | `main.py` | ESP32 boards, micro:bit | `micropython` |
| micro:bit C++, with `MicroBit.h` and Lancaster's DAL | `NAME.ino` that includes `MicroBit.h` | micro:bit | `microbit` |

- `{sim} sketch BOARD new NAME [WORD]` gives a board a new sketch with a small start in that language. Without the word it stays with the language of the board's sketch.
- `{sim} sketch BOARD use NAME` gives it another sketch of the project.
- `{sim} sketch BOARD copy PATH` copies a sketch from outside into the project. The original stays as it is.

Which language to write in:

- The board's sketch has code already: its own language. Do not rewrite it in another one unless the person asks for that.
- The person names a language: that one, if the table has it for the board.
- Otherwise: Arduino C++. A new board has a folder with an empty Arduino C++ sketch, which you can fill at once. The person sees a choice of
  languages on the board's Sketch page until there is code, so nothing needs to be asked first.

## Build and run

- `{sim} upload BOARD` compiles one board and loads it. The other boards keep running.
- `{sim} play` builds what changed and starts the circuit.
- An ATtiny gets its program as on a real bench, from an Arduino Uno with the ArduinoISP sketch. Wire the Uno's 10 to `RES`, 11 to `0`,
  12 to `1`, 13 to `2`, 5V to `5V` and GND to `GND`. `{sim} isp CHIP` puts ArduinoISP on the Uno and says what is missing, and
  `{sim} upload CHIP` compiles the chip's sketch and writes it. The chip keeps it, also in the saved project, so `{sim} play` never
  uploads to it. After that the Uno can get its own sketch back with `{sim} sketch UNO use NAME`, and the four wires can go.
- MicroPython needs no compiler: `{sim} upload BOARD` puts the firmware and the `.py` files on the board, which takes a second. An error in the code shows
  in `{sim} serial BOARD`, with its line, and not in the build. The ESP32 boards run MicroPython 1.29, the micro:bit its own 1.1.1.
- A MicroPython sketch holds `main.py`, other `.py` files beside it that it can import, and on an ESP32 the files of its `data` folder, which stand in the board's `/data`.
  There is no `lib` folder, and `mip` works only where the router has internet. Put a driver as one more `.py` file beside `main.py`.
- micro:bit C++ is the native framework of version 1: `MicroBit uBit;` and `uBit.init();`, then `uBit.display`, `uBit.io`, `uBit.serial` and the rest. The functions
  `setup()` and `loop()` are Arduino's and do not belong there. CODAL is version 2 of the board, which is not here.
- A micro:bit's Arduino C++ is built with Arduino's nRF5 core. Read the buttons with `digitalRead(5)` for A and `digitalRead(11)` for B, which are LOW while pressed, and press them
  with `{sim} press BOARD.A`. Light the display row by row: one of the pins 26, 27, 28 HIGH and the column pins 3, 4, 10, 23, 24, 25, 9, 7, 6 LOW, about 5 ms each.
  Libraries for AVR chips only do not compile for it: Servo, EEPROM, SoftwareSerial, Tone. In MicroPython use `from microbit import *`. Two micro:bits hear each other's radio; Bluetooth is not here.
- The answer holds the compiler's output. `{sim} log BOARD` shows it again. The first build for an ESP32 takes minutes. When the
  answer says that it is still building, use `{sim} wait`.
- Libraries come from the person's Arduino libraries. When one is missing, ask the person to install it under Resources.

## Serial

- `{sim} serial BOARD` shows what the board printed. `{sim} send BOARD 'on\n'` types into it.
- At a MicroPython board, `{sim} send BOARD '\x03'` is Ctrl+C, which stops the program and gives the prompt `>>>`. Then a line ends with `\r`:
  `{sim} send BOARD 'print(1 + 1)\r'`. `'\x04'` is Ctrl+D, which starts `main.py` again.
- The monitor follows `Serial.begin()`. When the text is unreadable, compare the rates. `{sim} baud BOARD 115200` sets the monitor.
- Between two boards: TX to RX and RX to TX, the GND pins joined, and the same rate in both sketches. `{sim} status` names what is
  wrong with a line. An ESP32 can also use `Serial1` and `Serial2` with their pins given to `begin`.
- The Uno's hardware serial is on pins 0 and 1. `SoftwareSerial` works on its other pins up to 57600 baud, with another Uno or an ESP32.
  On an ESP32 use `Serial1` or `Serial2` instead.
- A micro:bit's `Serial` goes over USB only. Its pins 0 and 1 are ordinary pins.
- An ATtiny has no USB and no Serial Monitor: wire its pin 0 (TX) to the RX pin of another board, and let that board's sketch print
  what it receives. 9600 baud is a good rate for it.

## What to expect

- In MicroPython an ESP32 has `machine`, `neopixel`, `network`, `socket`, `bluetooth` and the rest of its firmware, with the same limits as below. Its `SoftI2C` and `SoftSPI` reach
  the parts as well as `I2C` and `SPI` do.
- On an ESP32 the WiFi library works: joining a `wifi-router`, web servers and clients, HTTPS, Firebase, its own network with
  `softAP`, and boards that talk to each other. So does Bluetooth Low Energy with the BLE and NimBLE libraries. Classic Bluetooth
  (`BluetoothSerial`) and ESP-NOW do not. An Uno has neither.
- Files in a sketch's `data` folder are in the flash of an ESP32 as LittleFS after a build. A sketch with a web server or HTML files
  has a **Web** tab that shows its pages to the person.
- `{sim} inspect BOARD` shows the board's address, and a link to its web page for this computer.
- `Wire` and `SPI` of an ESP32 reach the OLED, the LCD with I2C and the TFT on any pins. Use the library's hardware bus, because
  the ESP32 boards read and set single pins only every few milliseconds. Use an Uno for the DHT sensors, the ultrasonic sensor, the LCD
  without I2C and shift registers, whose signals are faster. The Inspector says so on such a part.
- A sketch with WiFi and Bluetooth together is often too large for the usual partitions. The build then uses Huge APP by itself.
- Print short lines at a slow pace, such as one every 500 ms, so that you can read them.
- Check a result with `{sim} serial`, `{sim} inspect` and `{sim} screenshot circuit`, and not from the code alone.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
