---
name: simulator-boards
description: The Arduino Uno, the ESP32 boards, the micro:bit and the bare ATtiny chips in MCU Simulator. Covers board data, pin names, header positions, drawings, the USB plug, the board limit and what each board can do. Read before changing a board, its pins or its SVG.
---

# Boards

## Where a board is defined

- ESP32 boards are rows in `sim/esp32.py::ESP_BOARDS`. Each `sim/esp32.py::EspBoard` holds the emulator machine, chip, drawing and header pins in their physical order. Other names for the same board go in `sim/esp32.py::ESP_BOARD_ALIASES`. This table feeds the library card, the canvas, the command line and the compiler target.
- The Uno's pins are in `sim/avr/machine.py::BOARD_PINS`, and its headers in `gui/canvas_items.py::BoardItem`.
- The ATtiny25, 45 and 85 are boards too: `sim/avr/attiny.py::AVR_BOARDS` holds every AVR chip by its board key, and `sim/power.py::ATTINYS` the three keys. Their pins are `sim/avr/attiny.py::ATtiny.PINS`. The RESET pin (PB5) is the terminal RES and VCC the terminal 5V, so that supplies and reset work as on the other boards.
- The micro:bit is two boards, `sim/power.py::MICROBITS`: `microbit` alone, where wires fit on its five large pads, and `microbit-breakout` with every pin of its edge on a header. Both are `sim/arm/nrf51.py::MicroBit`. Its pin table `sim/arm/nrf51.py::EDGE` says what else hangs on each pin.
- `sim/boards.py::CHIP_BOARDS` holds every board whose processor runs inside the simulator, by its key: the AVR chips and the micro:bit.
- Voltage limits and typical current are in `sim/power.py`, with one row for each board key.

- `gui/languages.py::languages` says which languages a board takes. See `simulator-languages`.

A board key such as `esp32` or `uno` is written into saved projects. Never rename one. Add an alias instead.

## Pins

- `sim/esp32.py::EspBoard.gpio_pins` lists what can be wired as GPIO. It comes from the header rows, so a pin that is None there exists on the drawing but cannot be wired.
- `sim/esp32.py::EspBoard.uart_pins` gives TX0 and RX0.
- The label a person reads can differ from the key. `sim/power.py::input_label` writes VIN for the 5 V input of boards whose print says VIN.

## The drawing and the terminals

The terminals must sit on the drawn holes, for every board. This is an owner's rule.

- Drawings are in `../src/assets/simulator_models/BOARDS`, one folder for each board.
- An ESP32 drawing has a group with the id sim-pins, with one marker on the centre of each hole. `gui/canvas_items.py::_marked_pins` reads it. Without the group, the x and y values of the header rows are used.
- `gui/canvas_items.py::BoardItem._load_esp_pads` stretches the drawing so that both pin columns land on the wiring grid. The drawing follows the terminals, so they cannot drift apart.
- The USB socket is placed by `gui/canvas_items.py::BoardItem.ESP_USB_SOCKETS`, measured in pin steps from the first pin. One above the first pin gets its plug from above, as on the XIAO.
- An ATtiny is only the chip. `gui/canvas_items.py::BoardItem._load_chip_pads` puts its eight legs in two rows, 15 apart in a row and 45 between the rows, so it stands over the middle of a breadboard like the other ICs. Its drawing uses their measures, `gui/canvas_items.py::ICItem.DIP`. It has no lights, no button and no USB: `gui/canvas_items.py::BoardItem.chip` is True for it.
- A micro:bit's drawings are in `../src/assets/simulator_models/BOARDS/micro-bit`, with 20 units for one pin pitch. `gui/canvas_items.py::BoardItem.MICROBIT_PINS` has the places of its pads and header pins, which the sim-pins group repeats. Its USB plug comes from above, so it has a drawing of its own.
- The Uno has its own drawing and layout, which the owner likes as they are. Leave them alone.

If you replace a drawing, keep or redraw the sim-pins group, then run the guard below. Old projects follow the new positions through `gui/schematic.py::_reattach`.

## Lights

`gui/canvas_items.py::BOARD_LAMPS` holds each board's lights, measured in the drawing's own units after any group transform, with the colour each one shows when lit. The names say what drives them: "on" is power, "tx" and "rx" are the serial lines, "data" is both of them on a board with one light for it, and "l" is the Uno's D13. A drawing shows its lights unlit. `gui/canvas_items.py::BoardItem.set_lamps` gives the levels, and names a board lacks are skipped. On the DevKitC V4 the two unnamed parts above the USB socket serve as the red and the blue light. "rgb" is the RGB LED of the ESP32-S3 (GPIO48) and the ESP32-C3 (GPIO8), `sim/esp32.py::EspBoard.rgb_pin`; the emulator reads its colour from the RMT transmitter. The ESP32-C3 has no light for data, so `gui/canvas_items.py::DATA_RGB` blinks there until the sketch lights that LED itself. "tx", "rx" and "data" follow every serial port of the board. The Uno's TX and RX are red, as the owner asked. An upload blinks both, for as long as it would take at 115200 baud, and `sim/light.py::DataLight` shows even one short line in at least one picture. The power light dims with an overloaded USB supply. The micro:bit's 25 lights are led0 to led24, row by row. `sim/arm/nrf51.py::Gpio.lights` works out how long the sketch lit each one, because it lights one third of them at a time.

The camera boards have "l" and "flash" from `sim/esp32.py::EspBoard.lamps`: lights on a GPIO that may have no pin on the header, each with the level that lights it. `gui/esp_session.py::EspSession.lamps` reads them from the emulator's last sample.

## Camera boards

- A row in `sim/esp32.py::ESP_BOARDS` with a `camera` has one. `sim/camera.py::CameraPins` holds its lines in the names of Arduino's `camera_pins.h`, and `selftest/test_camera.py::check_pins` compares them.
- `sim/esp_link.py::sources` puts `esp32_link/camera.c` behind link.c for such a board. Espressif's esp32-camera runs as it is. Only its registers (SCCB) and its picture buffers end in camera.c, which asks `sim/camera.py::Camera` over I2C's messages, at an address that no part can have. So link.c, its messages and the MicroPython firmware did not change.
- `sim/camera.py::Camera.transfer` runs on the network's thread and must never wait. `gui/pc_camera.py::PcCamera.take` makes a picture on a thread of its own, and the sketch asks until it is there.
- `gui/main_window.py::MainWindow._refresh_live` tells `gui/pc_camera.py::PcCamera.sync` which running sketches have their camera on. Nothing else opens it. MCU_SIM_CAMERA set to `test` gives the test picture.
- `sim/esp32.py::EspBoard.psram` adds the memory that pictures need, in the emulator and through `sim/esp32.py::EspBoard.target` in the compiler. The XIAO's Serial is UART0, because the emulator has no USB of its own.
- `sim/esp32.py::EspBoard.names` are the names on the board's print, such as D4, for the tooltip of a pin.

## USB plug

`gui/canvas_items.py::BoardItem.usb_enabled` is the person's choice and is saved. `gui/canvas_items.py::BoardItem.set_usb_connected` is what the plug does now. A click on the plug changes the person's choice, also while the simulation runs. There is no other switch for it. The plug goes in on Play and comes out on Stop. `gui/main_window.py::MainWindow._sync_board_power` joins the two. What the plug can deliver is in `simulator-electrical`.

The board runs from a good supply on another pin also while USB is plugged in. See `simulator-electrical`.

## Reset button

`gui/canvas_items.py::RESET_BUTTONS` holds the body of the button named RESET, RST or EN, in the drawing's own units. `gui/circuit_canvas.py::CircuitScene.board_control_at` tells whether the pointer is on it or on the USB plug. An Uno is held by `sim/engine.py::SimulatorEngine.hold_reset_button`. An ESP32 board is in `sim/engine.py::SimulatorEngine.esp_held` while its button is down: it keeps its power, its emulator is stopped, and it boots again when the button comes up.

## Buttons that a sketch reads

`gui/canvas_items.py::BOARD_BUTTONS` holds the buttons A and B of the micro:bit. They work while the simulation runs: a click holds one down until the mouse lets go, and a right-click keeps it down, as on a pushbutton. While it is stopped, a click there takes hold of the board. `sim/engine.py::SimulatorEngine.press_button` passes them on, and the button pulls its pin LOW on the map too.

## How many

`gui/circuit_canvas.py::MAX_BOARDS` limits the boards in one circuit, also of the same kind. Each Uno, ATtiny and micro:bit has a processor of its own in the engine. `gui/circuit_canvas.py::CircuitScene.can_add_board` is the only place that decides.

## Checks

- `selftest/test_wiring.py::check_board_artwork`: terminals on the holes, for every ESP32 board.
- `selftest/test_wiring.py::check_chip_artwork`: the legs of the ATtiny, in the order of its data sheet.
- `selftest/test_attiny.py`: everything inside the ATtiny and its power.
- `selftest/test_microbit.py`: everything inside the micro:bit, its power, and both boards with parts.
- `selftest/test_wiring.py::check_microbit_art`: its pads, lights, buttons and USB plug sit on the drawings.
- `selftest/test_uno_sketch.py::check_board_art` and `selftest/test_uno_sketch.py::check_board_library`: the Uno's drawing and the library cards.
- `selftest/test_lamps.py`: every light sits on its drawn LED, in its colour, and follows power and serial data.
- `selftest/test_wiring.py::check_board_controls`: the USB plug and the reset button of every board take a click.
- `selftest/test_parts.py::test_board_power`: accepted voltages.
- `selftest/test_camera.py`: the camera boards.
- `selftest/test_esp32.py`: flash images, and the real emulator with `--qemu`.

To add a board, follow `simulator-add-board`.
