---
name: simulator-add-board
description: Step by step guide for adding a new board to MCU Simulator, from the emulator check and pin data to the drawing, power limits, tests and docs. Use when asked to add or support another ESP32 board or another microcontroller.
---

# Add a board

Read `simulator-boards` first.

## Before you start

Find out what can run its code.

- **A chip that the Espressif emulator supports:** follow the steps below. This includes another board with a chip that is already here, which is mostly data and a drawing.
- **Another ATmega328P board, such as a Nano:** the processor is ready, but the engine and the canvas treat the Uno as the only board of that kind. Plan that change first.
- **Another chip with a Cortex-M0, or another nRF51 board:** `sim/arm/core.py` is the processor, and `sim/arm/nrf51.py` shows how a chip and a board go around it. Add the board to `sim/boards.py::CHIP_BOARDS`.
- **Any other chip:** it needs a processor or an emulator before anything else. Tell the owner what is missing instead of adding a board that cannot run.

Use the maker's pinout and datasheet, and keep the links for the README.

## Steps

1. **Data.** Add a row to `sim/esp32.py::ESP_BOARDS` with a new key. The key is permanent, because projects save it. List the header pins in their physical order, with None for a pin that cannot be wired. Add common other names to `sim/esp32.py::ESP_BOARD_ALIASES`.
2. **Chip.** A new chip also needs its flash layout, checked by `sim/esp32.py::prepare_flash`, its serial pins in `sim/esp32.py::EspBoard.uart_pins`, and an emulator in `sim/esp32.py::qemu_executable`.
3. **Power.** Add its typical current to `sim/power.py::BOARD_AMPS`, its USB limit to `sim/power.py::usb_amps` if it is not an ESP32 board, and its restart voltage to `sim/usb_rail.py` if it differs from the other ESP32 boards. Check `sim/power.py::input_limits`, `sim/power.py::input_label` and the damage levels in `sim/stress.py::stress_readings` against the datasheet.
4. **Drawing.** Put the SVG in a folder of its own under `../src/assets/simulator_models/BOARDS`. Add the sim-pins group with one marker on every hole. Add the socket to `gui/canvas_items.py::BoardItem.ESP_USB_SOCKETS`, its lights, drawn unlit, to `gui/canvas_items.py::BOARD_LAMPS`, and its reset button to `gui/canvas_items.py::RESET_BUTTONS`. That folder is outside SIMULATOR, so tell the owner that it changes.
5. **Compiler and languages.** `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` takes the target name from `sim/esp32.py::EspBoard.fqbn`. Give the board a `target` when Arduino has it under a name of its own, and `psram` when it has that memory. `gui/languages.py::languages` says which languages it takes. An ESP32 chip that is new here also needs its MicroPython firmware from `build-micropython.sh`.
6. **Library, canvas and command line.** These read the table, so there is nothing to add. Check that the card, the placed board and `--board` all show it.

## Test

- `selftest/test_wiring.py::check_board_artwork` goes over all ESP32 boards. Look at the board too, with wires on the first and the last pin of each side.
- `selftest/test_uno_sketch.py::check_board_library`, then `selftest/test_parts.py::test_board_power` with rows for the new board.
- `selftest/test_esp32.py` with `--qemu`: it starts, prints on serial, reads a button and drives an LED.
- Save a project with the board, open it again, then undo and redo.
- Break it with too much voltage. It must burn, stay broken and come back on Reset.

## Finish

Name the pins to avoid in `mcu_simulator/assistant/skills/simulator-parts/SKILL.md`, or `selftest/test_assistant.py` fails. Update the tables in `README.md`, `simulator-boards` for anything new about this kind of board, and run `selftest/test_skills.py`.
