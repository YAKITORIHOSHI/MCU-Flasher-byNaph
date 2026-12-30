---
name: simulator-sketches
description: How MCU Simulator builds and runs code. Covers Play, Pause, Stop, Reset, Compile and Upload, stored builds, Arduino CLI, the processors of the Uno and the micro:bit, the ESP32 emulator and its limits, and serial. Read before changing how code is compiled, loaded or run.
---

# Sketches and running

## What the buttons do

| Action | Result | Code |
| --- | --- | --- |
| Play | Builds only the sketches that changed, then runs all boards | `gui/main_window.py::MainWindow._play` |
| Pause | Freezes boards and circuit, and keeps the picture | `gui/main_window.py::MainWindow._pause` |
| Stop | Switches the circuit off, resets and repairs it, and unlocks editing | `gui/main_window.py::MainWindow._stop_simulation` |
| Reset | Restarts all boards with the code they have and repairs damage, without compiling. Clears the Build Console and Serial Monitor of every board | `gui/main_window.py::MainWindow._reset` |
| Compile & Upload | Builds one sketch and loads it onto that board only | `gui/main_window.py::MainWindow._upload` |
| A board's own RESET, RST or EN button | Holds that board in reset, repairs nothing | `gui/main_window.py::MainWindow._hold_board_reset` |

- A failed build never touches the program that is running. A window names the board and opens its Build Console on request. Nothing switches pages by itself.
- An upload to a stopped simulation waits for Play.
- A circuit with no board can also be played, for example a supply and an LED.
- Each board has its own sketch, serial page and state, in `gui/main_window.py::_BoardProgram`.

## Languages

A sketch is Arduino C++, plain C, native micro:bit C++ or MicroPython. See `simulator-languages`.

## Building

- `gui/main_window.py::MainWindow._request_run` first calls `gui/code_editor.py::CodeEditor.sync`, so a build has the last keystrokes. See The sketch editor in `simulator-interface`.
- `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` runs Arduino CLI in a folder of its own. It never changes the person's Arduino settings or their sketch folder.
- `gui/build_cache.py::Firmware` keeps finished builds. The name covers the code, board, tools and libraries, and every file the compiler read is checked again before reuse. Anything new that affects a build must become part of that name, or an old program will run.
- `gui/build_cache.py::Workspace` keeps ESP32 build folders, so a small edit does not rebuild the whole core. The first build with WiFi and Bluetooth can take minutes, so an ESP32 build is stopped only after 15, and any other after 3.
- Several boards build side by side, in `gui/main_window.py::MainWindow._request_run`.
- Each board builds the sketch of its own folder, `gui/sketch_project.py::BoardSketch`. See `simulator-projects`.
- `gui/sketch_project.py::Sketch` is one sketch with its companion files. It checks names, because they can come from someone else's project. `gui/sketch_project.py::Sketch.code` is the part that a compiler sees, so a changed note never makes a build out of date.
- `sim/host.py::arduino_cli` finds the CLI in the Simulator's private folder, in MCU Flasher, or on PATH, in that order. `gui/uno_sketch.py::_shared_arduino_inputs` finds MCU Flasher's boards and libraries.
- `bootstrap.py` installs board cores from the bundled indexes without waiting for a fresh signature. It installs Servo from a pinned zip.
- An ATtiny is built with ATTinyCore, `sim/host.py::attiny_core`, on the Uno compiler's avr-gcc. Its own Wire, SPI, Servo and EEPROM are named one by one with `--library`, because Arduino CLI would take an installed library of the same name, which does not know the chip.
- A micro:bit is built with Arduino's nRF5 core, `sim/host.py::microbit_core`, and a compiler of its own, `sim/host.py::arm_gcc`. That one is in a short folder, because its headers are nested deeply and Windows stops at 260 characters. `gui/uno_sketch.py::MICROBIT_LINK` leaves out one warning that the core asks for at every build.
- `windows_compile.py` starts the compiler on Windows. There Arduino CLI sometimes looks into a library before it has made the folder for what it finds, and then fails on a file that ends in libsdetect.d. `gui/uno_sketch.py::ArduinoSketchPanel._finished` compiles once more then.

## Programming an ATtiny

- `sim/isp.py::Upload` is what avrdude is in real life: it speaks STK500 version 1 at 19200 baud to the Uno's serial port. On the Uno runs Arduino's unchanged example, `assets/ArduinoISP`, and `sim/isp.py::ChipLoader` answers in the chip while its RESET is low. `sim/engine.py::SimulatorEngine._to_usb` keeps those bytes out of the Serial Monitor.
- `gui/chip_programming.py::ChipUploads` holds the finished builds and sends one after the other. A stopped circuit starts first, because the Uno has to run. `gui/main_window.py::MainWindow._compiling` counts an upload too. An upload that ends in the middle restarts the Uno (`sim/engine.py::SimulatorEngine.drop_upload`), or the sketch there would wait for the rest of a command and hold the chip in reset.
- An ATtiny's `image` in `gui/main_window.py::_BoardProgram` is what its memory holds. Play never changes that. `inherited` marks a chip from a project before uploads went through an Uno: Play still builds and loads its sketch.
- `gui/main_window.py::MainWindow._targets` says whose sketch an Uno's Sketch and Build pages show. Use `gui/main_window.py::MainWindow._show_sketch` to open a board's sketch, because an ATtiny has no such page.
- The EEPROM and the fuses of the chip cannot be written this way.

## Secret Keys

- The small key beside the file tabs opens MCU Flasher's Secret Keys window, with its password. `gui/main_window.py::MainWindow._open_secret_keys` loads it only then.
- A build gets the keys that its sketch uses in a header, the way MCU Flasher does it. `../main/core/secret_keys.py` finds the values and writes the header into the build's own folder, never into the sketch.
- `gui/uno_sketch.py::ArduinoSketchPanel.refresh_key_digest` puts a fingerprint of the used keys into the name of a stored build, so a changed key builds again. A key's value never goes into a name, a log or a project file.

## The Uno and the ATtiny

- After an instruction that allows interrupts, one more runs before the first interrupt, as `sim/avr/core.py::AVRCPU.run` does with `irq_from`. avr-gcc moves the stack pointer on that promise. Without it an interrupt lands between the two halves now and then, and writes over the sketch's variables. `selftest/test_cpu.py::test_interrupt_waits` keeps it.
- `sim/avr/core.py` is the processor and `sim/avr/peripherals.py` the timers, serial, ADC, I2C, SPI and watchdog. `sim/avr/machine.py::ATmega328P` joins them. `sim/avr/machine.py::AVRMachine` is what every AVR chip shares.
- `sim/avr/attiny.py` is the ATtiny25, 45 and 85: the same processor with their own registers, Timer 1, USI, comparator and ADC. It has no serial port and no I2C unit, so a sketch moves those lines itself. `sim/soft_i2c.py::SoftI2C` reads the bits of any I2C bus made that way and answers for the parts on it. While nothing else is on those two pins, the nets are left out of a transfer, which keeps a display in real time. Its `Serial` receives with the comparator, by voltage.
- Asleep, the processor stands on its SLEEP instruction until an interrupt, and its timers stop in every mode but idle. The watchdog runs on.
- The processor has two builds from one source: plain Python, and a faster one made by `build_avr.py` and shipped in `prebuilt/`. `sim/avr/__init__.py::native_core_path` names the fast one after the source, so any edit to the core returns the app to the slow one until `build_avr.py` has run again. The fast build reaches registers without a bounds check, in `build_avr.py::_direct_registers`; an address that a sketch computes always keeps its check.
- `sim/firmware.py::load_firmware` reads hex, elf and bin files.
- Full speed is 16 MHz in real time. `sim/engine.py::Pace` keeps to it, in the circuit's own process and in `sim/engine.py::EngineThread`. That thread shares the window's program, so behind real time it still rests after every `sim/engine.py::EngineThread.WORK`. Keep that rest: Python lets only one thread run at a time, and without it Windows draws less than half as often as soon as a sketch drives servos.
- `delay()` and `micros()` read timer 0 all the time, so these reads decide how fast almost every sketch runs. The core answers them itself while the counter only counts up. `sim/avr/peripherals.py::AVRTimer._share` tells it from when to when, and a change of the timer's registers ends that. The other reads go through `sim/avr/peripherals.py::AVRTimer.sync`. Measure before and after a change there, and keep `selftest/test_cpu.py::test_timer0_reads`, which compares both ways.
- `sim/avr/peripherals.py::AVRTimer` follows the datasheet's mode tables, `WGM16` and `WGM8`. It jumps from one match, top or bottom to the next, and sets a flag when the counter leaves it, whether its interrupt is on or not. In the PWM modes a new OCRnx counts from the top or the bottom on, while the pin's reported duty follows at once. `selftest/test_cpu.py::test_timer1_modes` checks every mode, and `selftest/test_cpu.py::test_timer_jumps` the jumps. Simplified: ICR1 can be written in every mode, an output outside PWM can only toggle, and input capture is missing.
- `sim/tools/__init__.py::AvrAssembler` writes small test programs, so the processor tests need no compiler.

## The micro:bit

- `sim/arm/core.py::ARMCPU` is its Cortex-M0, with the cycles of ARM's manual, and `sim/arm/nrf51.py::MicroBit` the nRF51822 and the board around it: pins, interrupts, timers, RTCs, serial, I2C, SPI, ADC, PPI, GPIOTE, flash, watchdog, temperature and random numbers. It has the names of `sim/avr/machine.py::AVRMachine`, so the engine treats it as it does an Uno.
- Like the Uno's, the processor has a plain and a fast build. `build_avr.py` makes both and `sim/native.py::prefer_fast` loads them. Run it after an edit to `sim/arm/core.py` or its .pxd file. In C a shift of a byte or a half word is only 32 bits wide, so put it into a local of the .pxd file first. `selftest/test_microbit.py::check_processor` finds such a slip.
- Its Serial goes over USB, at any speed. Its radio reaches the other micro:bits on the map, `sim/arm/nrf51.py::Radio`. The accelerometer (0x1D) and the compass (0x0E) on its I2C lines answer as if it lay flat.
- `analogWrite` of its core switches pins in an interrupt, so the nets see every edge and `sim/light.py::LightOutput` shows the average.
- Not there: its Bluetooth, and version 2 of the board. In Arduino C++, libraries for AVR chips only, such as Servo, EEPROM and SoftwareSerial, do not compile for it, as with a real one.

## ESP32 boards

- `gui/esp_session.py::EspSession` runs one Espressif QEMU process for each board, with its own copy of the flash. `sim/esp32.py::prepare_flash` makes that copy from a sketch build, an MCU Flasher build or a merged image.
- Pins need our version of QEMU, built with `esp32-gpio.patch` by `build-qemu.sh` and shipped in `prebuilt/`. `bootstrap.py::prepare_qemu` unpacks it and `sim/esp32.py::qemu_executable` finds it. A stock QEMU gives serial only.
- Pin states arrive in samples, through `gui/esp_session.py::EspSession.poll_gpio` and `sim/engine.py::SimulatorEngine.apply_esp_gpio`. So the circuit sees an ESP32 pin at intervals and not every edge, while the Uno's pins are exact.
- The link carries digital pins, LEDC PWM, single ADC readings and the colors that the chip's RMT sends to NeoPixels.
- The emulator measures in a straight line up to the end of each attenuation's range, and link.c has the same numbers as the chip's calibration, so `analogReadMilliVolts` and MicroPython's `read_uv` give the voltage at the pin.
- Colors come whole: `esp32-gpio.patch` reads the bits of a transmission as a WS2812 would, for each pin, and tells them once with the next sample. `gui/esp_session.py::EspSession.pixels` holds them until `sim/engine.py::SimulatorEngine.esp_pixels` gives them to the part on that pin, and `gui/esp_session.py::EspSession.rgb` keeps the first one for the LED on the board. The transmitter waits for memory that the sketch has not refilled yet, because a computer can be slower than the chip. Without that, a long strip shows the same colors twice.

- A sketch that scans a keypad sets a column and reads the rows a microsecond later, which no sample can follow. So the board answers itself: `sim/engine.py::SimulatorEngine.esp_contacts` finds the pins of a board that a key or a switch joins now, `sim/esp_link.py::Air.join` tells link.c, and that answers `gpio_get_level` from the chip's own outputs. `sim/engine.py::SimulatorEngine.esp_inputs` then leaves the board's own levels out of what it sends back, or an old one would count as another key. `sim/esp32.py::EspBoard.contacts_pin` tells the sketch whether it needs the link for that. With a resistor in a line of the matrix, or a library that reads the registers itself, the old way with its delay stays.

Not possible with this emulator today. Say so plainly instead of faking it:

- `analogRead` on GPIO5 of an ESP32-C3, which Espressif's own library refuses.
- GPIO interrupts from the circuit, continuous ADC, and fades driven by interrupts.
- Classic Bluetooth, ESP-NOW, and pairing with a code.
- Fast signals on single pins, such as a DHT11 or DHT22, an HC-SR04, a shift register or an LCD without I2C.
- The radio, I2C and SPI in a finished image that this app did not compile, such as MicroPython from its own website.
- A library that writes the SPI registers itself, such as TFT_eSPI. The link sees the core's own SPI only, so Adafruit's libraries work.

## WiFi, Bluetooth, I2C and SPI of the ESP32 boards

The emulator has no radio, and its I2C and SPI end inside. It does have a network device, so everything goes through that:

1. `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` adds `esp32_link/link.c` to each ESP32 sketch. `sim/esp_link.py::linker_options` reads the names in it and tells the linker to use its functions in place of the drivers, with `--wrap`. The Arduino core, the TCP/IP stack and the Bluetooth host stay the real ones. A new function in link.c needs nothing else. MicroPython's firmware has `esp32_link/micropython.c` in it, which is link.c and the drivers that MicroPython calls. After a change to either, run `build-micropython.sh` again.
2. `gui/esp_session.py::EspSession` gives QEMU a socket for the device. `sim/esp_link.py::Radio` is the other end, one for each board, and `sim/esp_link.py::Air` joins them with the routers and phones on the map. The messages have the same numbers in link.c and in `sim/esp_link.py`, and `selftest/test_radio.py::test_numbers` compares them.
3. `sim/network.py::Host` is the network of a router. It answers ARP, DHCP and DNS and carries each connection over an ordinary socket of this computer, so it needs no rights on any system. `sim/network.py::Host._outside` decides what a board may reach. This computer itself and its link-local network stay closed. Keep that, because a sketch can come from anyone.
   With **Same network as this computer** the router has the address and the range of the real one, from `sim/lan.py::read`. `sim/network.py::Host.prepare` finds a free address for each board, and the host answers ARP for the real devices, which then get ordinary connections. Without a network the router has its own address.
   For the other way, `sim/lan.py::Gate` starts `sim/lan_helper.py` with pkexec or a UAC prompt. The helper adds one address to the adapter and a firewall rule, and removes them when the line to the app closes. It is a plain Python file without imports from here, because it runs with an administrator's rights: keep it small, and check every argument in it.
4. `sim/bluetooth.py::Controller` is the radio under the sketch's Bluetooth host and speaks HCI. `sim/bluetooth.py::Phone` is the other end for the person.
5. A transfer on I2C or SPI arrives with its pins, for SPI also with the levels of all outputs, so a display hears its DC and CS as they were. SPI that only sends does not wait: link.c collects transfers as runs, one for each change of the outputs, and its own task sends many of them in one frame. A mutex and a frame for every byte took 4 µs each and made a full TFT picture last a second. `sim/engine.py::SimulatorEngine.esp_i2c` and `sim/engine.py::SimulatorEngine.esp_spi` look up the parts on those pins. I2C waits for the answer, so an address scan finds what is wired. SPI waits only on a bus where something can answer: `sim/engine.py::SimulatorEngine.esp_spi_readers` tells link.c the MISO pins of the devices as the board starts. While a sketch reads a block with the same byte, as from an SD card, the answer brings up to `sim/engine.py::ESP_AHEAD` bytes more, and link.c takes the next ones from there.

`gui/web_bundle.py::add_web_bundle` puts the sketch's `data` folder into the image as LittleFS. An ESP32 is compiled with FlashMode dio, because the emulator loses the first byte of a data read in qio, and then no file system mounts. The ESP32-S3 reads well in both.

A sketch with WiFi and Bluetooth is often larger than the usual partitions allow. The build then runs once more with Huge APP and says so in the Build Console, because a real board needs the same choice.

## Serial

- Each board has a `gui/panels.py::SerialPanel` for the port behind its USB plug, which is UART0 on an ESP32. Its baud rates are MCU Flasher's list, and no rate is ever added to one menu alone.
- `sim/uart.py::received` gives what arrives when sender and receiver use different rates. The monitor and the lines between boards use it, so a wrong rate is unreadable instead of silently right.
- Wired TX and RX with a shared GND link two ports, on two boards or on one, in `gui/main_window.py::MainWindow._update_uart_links`. Two boards on USB share the computer's ground. The Serial page says what is wrong with a line: another rate, no common ground, or TX wired to TX.
- `gui/esp_session.py::EspSession` has a socket for every UART of an ESP32 and reads the rates and pins that the sketch chose from the emulator, so Serial1 and Serial2 work on other pins as well. `sim/uart.py::EspUarts` knows the registers. `esp32-gpio.patch` makes the emulator keep which pin each RX uses; never guess an RX pin from the wires.
- The Uno has one hardware port, and SoftwareSerial for the rest. Bytes between hardware ports travel whole. Where a hardware port meets another pin of an Uno, `sim/uart.py::LineSender` puts them on the wire bit by bit and `sim/uart.py::LineReader` reads them, on that Uno's clock.
- SoftwareSerial works up to 57600 baud. A real Uno is unreliable above that as well. An ESP32 cannot use SoftwareSerial, because its pins arrive in samples; it has free hardware ports.
- Two Unos on one wire take turns. `sim/engine.py::SimulatorEngine._on_hub_input` hands on each edge one turn later, so the time between edges stays right.
- An Uno whose sketch leaves its memory, such as by calling itself without end, starts again like a real one. The engine never stops for it.

## Libraries

`gui/resources.py::Resources` is MCU Flasher's library browser with only the installed libraries and the library index. It installs into the same folders, so a build finds a new library at once. It never shows boards.

## Checks

- `selftest/test_cpu.py` and `selftest/test_alu_flags.py` for the processor.
- `selftest/test_builds.py` for Play, uploads and stored builds, with a stand-in compiler.
- `selftest/test_languages.py --compile` for every language of every board, from an empty sketch to a blinking LED.
- `selftest/test_uno_sketch.py --compile` for the real compiler, and `selftest/test_esp32.py --qemu` for the real emulator.
- `selftest/test_radio.py` for the radio without an emulator, and `selftest/test_esp32.py --radio` for a compiled sketch that uses all of it.
