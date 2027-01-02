---
name: simulator-testing
description: Every selftest of MCU Simulator, what it covers, what it needs and how to run it, plus how to write a new check. Read before running tests or saying that a change works.
---

# Testing

Each file in `selftest` is a program of its own. There is no test runner and pytest is not used. A file ends with an error code when something fails.

## Which Python

- Checks without a window: any Python 3.10 or newer.
- Checks with a window: the Python and the Qt folder that setup names in `setup.log`. See `simulator-platforms`. These also need the MCU Flasher checkout around this folder.

Run from the `mcu_simulator` folder:

```bash
python3 selftest/test_skills.py
python3 selftest/test_parts.py
QT_QPA_PLATFORM=offscreen "$PYTHON" selftest/test_gui.py     # PYTHON is the one with PySide6
```

On Windows the Python is `python.exe` in the local runtime named by `sim/host.py::PRIVATE_RUNTIME`. It does not read PYTHONPATH, so start a test through `-c "import runpy, sys; sys.path.insert(0, SITE); runpy.run_path(TEST, run_name='__main__')"`, where SITE is the `site` folder beside it. Add `-B -X utf8`, and set `QT_QPA_FONTDIR` to `C:\Windows\Fonts` for off-screen tests, or text has no width. Copy the checkout to a local folder first when it is on a network share. Measure speed inside a running QEventLoop, because QTest.qWait keeps Python's lock and slows the simulation down.

## What there is

| File | Covers | Needs |
| --- | --- | --- |
| `selftest/test_skills.py` | These skills still match the app | Python only |
| `selftest/test_cpu.py` | Uno processor, timers, serial, ADC, firmware files | Python only |
| `selftest/test_attiny.py` | ATtiny25, 45 and 85 with compiled sketches: pins, timers, sleep, Serial, I2C, SPI, power, and an upload through an Uno with ArduinoISP | Python only |
| `selftest/test_microbit.py` | The micro:bit: its processor against a real one, both boards with sketches for serial, interrupts, I2C, SPI, ADC, PWM, display and buttons, parts with their own libraries, power. `--compile` also builds a sketch for it | Python only, slow without the fast core. `--compile` needs PySide6 and Arduino CLI |
| `selftest/test_alu_flags.py` | Every arithmetic flag result | Python only, slow without the fast core |
| `selftest/test_parts.py` | Nets, power, undervolt, damage, every part | Python only |
| `selftest/test_components.py` | Every part, driven by a real Uno program | Python only, slow without the fast core |
| `selftest/test_chips.py` | Timers, flip-flops, counters, op-amp, comparators, optocoupler, L293D, PCF8574 and regulators in the circuits of their datasheets | Python only |
| `selftest/test_every_part.py` | Every kind of part and every board against the numbers of its data sheet: voltages, currents, thresholds, truth tables, timing, limits, polarity, and the same with short and with long looks. Fails for a kind without a check. Give it kinds or groups for a part of it, and `--table FILE` for a list of all | Python only |
| `selftest/test_new_parts.py` | Transistors, regulators, batteries, motors, relays, sensors, segments, infrared, generator and oscilloscope, and a sketch with IRremote and Adafruit's LED Backpack | Python only |
| `selftest/test_more_parts.py` | Inductor, bulb, light sensors, DIP and tilt switches, keypads, TMP36, soil and gas sensors, TIP120, small MOSFETs, bare relays, vibration and stepper motors, USB cable, NeoPixels, distance sensors, SD card, touch TFT, and sketches with Adafruit_NeoPixel, Stepper, VL53L1X, SD, Adafruit_ILI9341 and XPT2046_Touchscreen | Python only |
| `selftest/test_solver.py` | The circuit solver against the answers of spice-lite in `selftest/spice_reference.json`, diodes in series, and how many tries a supply's limit takes | Python only |
| `selftest/test_accuracy.py` | 81 circuits against ngspice, whose answers are in `selftest/spice_circuits.json`: voltages, waves and spikes. Then supplies above and below ground, what chips and contacts carry, and speed. Give it names, such as `waves`, for a part of it. `selftest/spice_circuits.py` holds the circuits | Python only. Making the answers again needs ngspice |
| `selftest/test_diagnostics.py` | What Diagnostics finds, and that it is silent about circuits that work, then its tab | Python, and PySide6 for the tab |
| `selftest/test_graphics_card.py` | The map drawn by the graphics card against the one drawn by the processor: every kind of part, displays, charges, both themes, and starts without a card. `KEEP=FOLDER` saves the pictures | PySide6. On Linux `xvfb-run`, which gives it a hidden screen. On Windows it opens a window |
| `selftest/test_own_core.py` | The circuit in a process of its own: the window's copy of every kind of part, Play, Stop, input, memories, speed, and what happens when the process or the window ends or hangs. Give it names, such as `parts`, for a part of it | Python only |
| `selftest/test_radio.py` | The ESP32's WiFi, Bluetooth, I2C and SPI link: the router's network, a stand-in for the real one, two boards and the phone | Python only. It uses sockets of this computer and no internet |
| `selftest/test_bootstrap.py` | Setup: updates, checksums, repair, refused systems, shipped files | Python only |
| `selftest/test_assistant.py` | The AI tab: the commands of an assistant, its instructions, and what it may not do | PySide6 and Arduino CLI |
| `selftest/test_projects.py` | Project and sketch folders, the project window with a stand-in Cloud, file tabs, Resources | PySide6 |
| `selftest/test_cloud.py` | Projects through the stand-in Cloud of `../direct/verify_cloud_sketch_service.py` to a second computer and back: every part, wire and joint, a circuit with 450 wires, a project that is renamed while it is open elsewhere, which copy opens, and what someone else's Shared Sketch ID opens. Give it names, such as `large_circuit`, for a part of it | PySide6 |
| `selftest/test_autosave.py` | The save every ten seconds: beside an assistant, a drag, a writer from outside and closing, the copy of an unsaved project after a crash, and that the window does not wait | PySide6 |
| `selftest/test_gui.py` | The whole window: Play, damage, reset, themes, saving | PySide6 |
| `selftest/test_lamps.py` | The boards' power, TX, RX and L lights | PySide6 |
| `selftest/test_wiring.py` | Canvas, routing, pin boxes, random circuits, schematic, table, Print, wire colors, projects, tabs, Pins page | PySide6 |
| `selftest/test_languages.py` | Which languages a board takes, and choosing one at the start. `--compile` builds and runs each of them in the real window, with a blinking LED and text on serial. Name boards after it to run only those | PySide6. `--compile` needs Arduino CLI, the emulator and the ESP32 compiler |
| `selftest/test_builds.py` | Play, uploads, stored builds, Secret Keys, with a stand-in compiler | PySide6 |
| `selftest/test_uno_sketch.py` | Board and part pictures, editor, Properties | PySide6. `--compile`, `--pwm`, `--fade`, `--servo` and `--servo-360` also need Arduino CLI |
| `selftest/test_editor.py` | Sketch editor: typing, brackets, indents, suggestions, undo, saving, several boards, font and width | PySide6. Monaco is skipped where Qt WebEngine is missing, and `--monaco` makes that a failure |
| `selftest/test_esp32.py` | Flash images | `--qemu` needs the emulator, `--sketches`, `--radio`, `--card`, `--pixels`, `--keypad` and `--web` also the ESP32 compiler. `--web` is the Web page with its Web Bundle. `--card` is the touch TFT with its SD card, `--pixels` are NeoPixels, and `--keypad` presses the keys of a keypad, with `--library` through the library Keypad. `--radio=esp32`, `--card=esp32` and `--pixels=esp32` run one chip |
| `selftest/test_camera.py` | The camera boards: pins, messages, every picture format and setting, and that the camera is on only while a sketch uses it. It never opens a real camera. `--sketch` compiles a sketch that takes pictures, and `--server` runs Espressif's CameraWebServer in the Web page. Add `=esp32-cam` for one board | PySide6. The options need the ESP32 compiler and the emulator |
| `selftest/screenshot.py` | Makes pictures of the window to look at | PySide6 |

## What to run

| You changed | Run |
| --- | --- |
| Anything | `selftest/test_skills.py` |
| `sim/pinhub.py`, `sim/power.py`, `sim/usb_rail.py`, `sim/stress.py`, `sim/dc_load.py`, `sim/circuit.py`, `sim/diagnostics.py`, `sim/parts/` | `selftest/test_solver.py`, `selftest/test_accuracy.py`, `selftest/test_diagnostics.py`, `selftest/test_parts.py`, `selftest/test_new_parts.py`, `selftest/test_more_parts.py`, `selftest/test_chips.py`, `selftest/test_every_part.py`, then `selftest/test_gui.py` and `selftest/test_wiring.py` |
| `sim/solver/`, `sim/transient.py`, `sim/waves.py`, `sim/metering.py` | The same, and `selftest/test_accuracy.py` first, once with the plain core and once with the fast one |
| `sim/avr/` | `selftest/test_cpu.py`, `selftest/test_attiny.py`, `selftest/test_alu_flags.py`, `selftest/test_parts.py`, once with the plain core and once with the fast one |
| `sim/arm/`, `sim/boards.py`, `sim/native.py` | `selftest/test_microbit.py`, once with the plain core and once with the fast one |
| `sim/engine.py`, `gui/main_window.py` | All of them |
| `sim/own_core.py`, `sim/circuit_process.py`, `sim/mirror.py` | `selftest/test_own_core.py`, then every window test |
| A part | `selftest/test_own_core.py parts` as well |
| `sim/esp32.py`, `gui/esp_session.py`, `esp32-gpio.patch` | `selftest/test_esp32.py` with `--qemu`, `--pixels` and `--keypad` |
| `esp32_link/link.c`, `sim/esp_link.py`, `sim/network.py`, `sim/bluetooth.py` | `selftest/test_radio.py`, and `selftest/test_esp32.py` with `--radio` and `--card` |
| Compiling or stored builds | `selftest/test_builds.py`, and `selftest/test_uno_sketch.py` with `--compile` |
| `gui/code_editor.py`, `gui/code_editor.html`, `gui/arduino_syntax.py` | `selftest/test_editor.py --monaco`, `selftest/test_uno_sketch.py` |
| Drawings and canvas | `selftest/test_graphics_card.py`, `selftest/test_wiring.py`, `selftest/test_uno_sketch.py`, `selftest/test_lamps.py`, and look at a screenshot |
| Launchers and setup | `selftest/test_bootstrap.py`, then start the app on that system, once with nothing installed |
| Files and projects | `selftest/test_projects.py`, `selftest/test_autosave.py`, `selftest/test_cloud.py` |
| `gui/assistant.py`, `gui/assistant_commands.py`, `assistant/` | `selftest/test_assistant.py` |

## Do not disturb the owner

- Always use the offscreen setting for window tests, and take `DISPLAY` and `WAYLAND_DISPLAY` out of the environment, so that no window appears on their desktop.
- Run window tests one at a time. They check timing, and two at once can fail for that reason alone.
- Never use the owner's open window or their projects for a test. Use a temporary folder.

## Writing a check

- A window test runs with the circuit in its own process, as the app does. One that has to reach into the running circuit sets MCU_SIM_CORE to `window` before it makes its window, as `selftest/test_graphics_card.py` does. Run `selftest/test_gui.py` and `selftest/test_wiring.py` both ways after a change to the engine.
- The other window tests set MCU_SIM_EDITOR to `plain`, so they start faster and need no WebEngine. Only `selftest/test_editor.py` runs Monaco.
- The numbers of a data sheet go in `selftest/test_every_part.py`. Write them down there yourself, and do not take them from the part's code.
- Behavior of a part or of power goes in `selftest/test_parts.py`, where it runs in a second and needs no window.
- What a person sees or drags goes in `selftest/test_wiring.py` or `selftest/test_gui.py`. Send real mouse and key events to the widget, not calls to private methods.
- Test the rule and not the number of pixels, unless the pixels are the rule.
- Check that the new check fails without your change.
- Name it in the Guard line of the rule it holds, in `simulator-user-rules`.

Passing tests do not show that something looks right. For a visible change, look at a picture as well. In your report, say what you ran and what you did not.
