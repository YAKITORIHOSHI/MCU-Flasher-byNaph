---
name: simulator-circuit-rules
description: The owner's own decisions about current, power and damage in MCU Simulator, each with their words, the code and the test that holds it. Read before any change to how a circuit behaves, and add new decisions about it here.
---

# What the owner decided about the circuit

This is a part of `simulator-user-rules`. The parts themselves are in `simulator-part-rules`. The map and the boards on it are in `simulator-map-rules`, wires and the schematic in `simulator-wire-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### Too much voltage breaks the part and the simulation goes on

- **Asked:** 2026-12-22, overvoltage must not stop the simulation. The Uno's IC breaks instead, and "Do it on every component".
- **Where:** `sim/power.py::BoardPower` keeps an overdriven board running, `sim/engine.py::SimulatorEngine.advance_stress` breaks it after a while, and `sim/engine.py::SimulatorEngine.run_idle` keeps the rest moving.
- **Guard:** `selftest/test_parts.py::test_damage_isolation`, `selftest/test_parts.py::test_supply_stress` and `selftest/test_gui.py::main`.
- **Ours:** the time until a part breaks, shorter for a bigger overload.

### Show a warning only while a part burns, and no label on a broken part

- **Asked:** 2026-12-22, "don't put the label on the overloaded/damage components just add warning if the component was burning before it actually breaks".
- **Where:** `sim/engine.py::SimulatorEngine.map_alerts` picks what the map shows, `gui/circuit_canvas.py::CircuitScene.refresh_stress` shows the badge, and `gui/damage_art.py::StressMarks` draws the heat and then the scorch marks.
- **Guard:** `selftest/test_gui.py::main`, `selftest/test_wiring.py::check_burning_label` and `selftest/test_parts.py::test_passive_stress`.
- **Ours:** a part that is above its rating, but not yet above its damage limit, gets no label on the map. The Diagnostics tab and the AI's commands still name it. The labels of undervolt, of a bench supply over its limits and of a short circuit are about the supply and stay. The toolbar counts burned out parts, and hovering the badge gives the measured value.

### A broken part stays broken until the simulation is reset

- **Asked:** 2026-12-22, "Damaged components must not be recovered just by lowering down the voltage", "it must need a reset simulation".
- **Where:** only `sim/engine.py::SimulatorEngine._reset_parts` repairs a part or a board.
- **Guard:** `selftest/test_parts.py::test_damage_isolation` and `selftest/test_gui.py::main`.
- **Ours:** Stop also repairs, because it ends the simulation. The Uno's own red button does not.

### Reset brings a broken board back with the code it had

- **Asked:** 2026-12-23, "Components was not working as intended if the MCU broke, reset should fix it but it requires me to re-compile and it should not have done that, keep the code working until changed".
- **Where:** `gui/main_window.py::MainWindow._reset`. Only `gui/main_window.py::MainWindow._request_run` compiles, and only a sketch that changed.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_gui.py::main`.

### Nothing lights, moves or shows a value until Play

- **Asked:** 2026-12-22, "DON'T START COMPONENTS OR DISPLAY ANYTHING IF THE SIMULATION WAS NOT YET RUNNING. E.g. DC PSU and LED".
- **Where:** `gui/main_window.py::MainWindow._circuit_on` decides, `sim/engine.py::SimulatorEngine.set_live` switches the circuit, and a part asks `sim/parts/base.py::Part.live`.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.
- **Also:** 2026-12-26, "Changes for AC/DC PSU behavior, they should have lighter color when the simulation is not running so that user may see what is the configuration of their external power." So a stopped supply shows what it is set to, on a paler display: `gui/canvas_items.py::paint_setting`. The function generator does the same.
- **Also:** 2026-12-26, with a picture of an LED on four AA cells: "It was already ON even if the simulator were not running yet." A battery brings its own voltage, so `sim/pinhub.py::PinHub._wire_branches` takes that away while the circuit is off. `selftest/test_new_parts.py::test_batteries` holds it.
- **Ours:** Pause keeps the picture as it is, and the supply's knobs can be set while stopped.

### Diagnostics warns about parts that will not run, and shows shorts as errors

- **Asked:** 2026-12-27, with a picture of another simulator's tab, its counts, a filter, groups, and for each problem a fix and the buttons "Wire it" and "Delete U4": "I want this too, it shows warning if the component will not run and error if the line for component will cause short circuit."
- **Where:** `sim/diagnostics.py::diagnose` and `gui/diagnostics_page.py::DiagnosticsPage`. The assistant gets the same list from `gui/assistant_commands.py::Commands.do_diagnostics`.
- **Guard:** `selftest/test_diagnostics.py::check_good_circuits`, `selftest/test_diagnostics.py::check_shorts`, `selftest/test_diagnostics.py::check_idle` and `selftest/test_diagnostics.py::check_window`.
- **Ours:** it is a view beside Circuit, Schematic and Components, because the row of the right side is full. What would burn is an error too. Nothing pops up: a count beside the name of the tab says that there is something. A click on a problem shows its part on the map.

### Boards have a red power light, and TX and RX lights that work

- **Asked:** 2026-12-23, L in "RED", "power color red indicator for ESP32 too". With two LEDs, one "should blink fast with inconsistent time interval". With three, "Red is the power, the Green is the Write/Transfer(TX), and the Blue is the Read/Receive(RX)". On 2026-12-24: "The blue LED on ESP32-S3 was not lighting up", and "if the ESP32 has only 2 LEDs it should be one for Power and the other one shares with Send/Received so it will blink with incosistent time interval, meaning it might be blinking too fast or light up consistently depending of what is happening." On 2026-12-25: "UNO R3 RX and TX does not light up red and not working properly." On 2026-12-27: "RX/TX light on UNO R3 won't blink, it must do what ESP32 does too LED blinking on reading and writing."
- **Where:** `gui/canvas_items.py::BOARD_LAMPS`, `sim/light.py::DataLight` and `gui/main_window.py::MainWindow._receive_serial`.
- **Guard:** `selftest/test_lamps.py::main` and `selftest/test_lamps.py::check_board_links`.
- **Ours:** the lights show every serial port of a board, not only the one behind USB. The ESP32-C3 has no second LED but an RGB LED, so that one blinks for the data until the sketch lights it itself. The Uno's TX and RX are red. One short line shows in at least one picture, however slow the window is, and an upload blinks both lights as on a real board. See `simulator-boards`.

### USB gives the Uno 0.5 A and ESP32 boards 2 A, and overloading it makes parts run badly

- **Asked:** 2026-12-22, "the USB power together with each MCU should only 5v@2A", with the real current of LEDs and servos looked up, and later that day "Use 0.5 A on the Uno". When USB is overloaded, "the servo won't run properly due to lack of power" or the LED is "too dim or fluctuating", and the person is led to an external supply.
- **Where:** `sim/power.py::usb_amps`, `sim/usb_rail.py::UsbRail`, `sim/parts/sensors.py::_ServoMotor.load_amps` and `sim/usb_rail.py::UsbRail.alert`.
- **Guard:** `selftest/test_parts.py::test_usb_undervolt` and `selftest/test_wiring.py::check_undervolt`.
- **Ours:** undervolt damages nothing, an Uno carries one servo's start without a warning, its fuse opens after a lasting overload, boards restart when the voltage gets too low, and the warning stands above the board, in the toolbar and in the board's Inspector.

### Current flows as in a real circuit

- **Asked:** 2026-12-23, "how actual a electricity flows from each component. Pull up and down resistor was not working fine."
- **Where:** `sim/circuit.py::solve` and `sim/pinhub.py::PinHub`.
- **Guard:** `selftest/test_components.py::test_inputs` and `selftest/test_components.py::test_resistors`.
- **Also:** 2026-12-29, "Some users won't use the App for MCU but only for electronics/electrical simulation only so we need to make this accurate as much as possible." Every part follows the curve of its datasheet, and `selftest/test_accuracy.py::test_steady_circuits` and `selftest/test_accuracy.py::test_waves` compare 81 circuits with SPICE. A circuit needs no board: it starts, runs, is measured and saved without one. See `simulator-solver`.
- **Also:** 2026-12-30, about a servo that trembled behind an NE556 while its knob stood still: "there was a problem on circuitry. So I need you to rundown on the components again!" The pulses are as even as those of a real one, `selftest/test_chips.py::test_servo_tester`. The same day: "Don't be selective and rundown others too not just that servo thing". So `selftest/test_every_part.py::main` measures every kind of part and every board against its data sheet, and fails when a kind has no check.

### A loose input is unsteady, and the app doesn't say so

- **Asked:** 2026-12-23, when an input's wire "were neutral and no charge at all", "The user need to put pull-up or down resistor on that to stabilize something like that and please don't add notice we won't be spoon feeding everyone."
- **Where:** `sim/pinhub.py::PinHub.loose_volts`. The Pins page shows only the value the pin reads.
- **Guard:** `selftest/test_components.py::test_inputs`.
- **Ours:** how fast the reading wanders.
- **Also:** 2026-12-25, about two buttons on an ESP32-S3 without resistors: "The line should be floating when pull resistor were not present and not a stable '+' charge or even '-'." With `INPUT` it floats and shows no charge. That sketch used `INPUT_PULLUP`, which turns on a real resistor inside the chip, so the line is held and shows +. The same test has both.

### 5 V wired to ground takes the board down

- **Asked:** 2026-12-23, "it does not even shorted and still continue to work properly", about the Uno's 5V pin wired straight to GND.
- **Where:** `sim/power.py::BoardPower.short_alert` and `sim/engine.py::SimulatorEngine.refresh_power`.
- **Guard:** `selftest/test_components.py::test_shorts` and `selftest/test_wiring.py::check_undervolt`.
- **Ours:** a shorted supply damages nothing and works again without the wire, as a USB port's protection does. An output pin shorted to ground does burn the board.

### Charge flows out to the parts, and a reading flows in

- **Asked:** 2026-12-24, "Change the direction of ground, make it just like + movement [...] the outgoing should also be the PWM/Digital writes/outputs from a component [...] Servo, the signal for the control was coming from a MCU or what ever PWM it is which was a write therefore it should be ongoing flow, while another example was DHT11 where in it provides reading therefore it should be an ingoing flow."
- **Where:** `gui/circuit_canvas.py::CircuitScene._refresh_power_flows`. A part names the pins a board reads it from in `sim/parts/base.py::Part.READINGS`, and `gui/circuit_canvas.py::CircuitScene._reading_paths` finds the wires from there to the board.
- **Guard:** `selftest/test_wiring.py::check_flow_direction`.
- **Ours:** with a bench supply, + and ground start there and pass through the boards. A display's I2C wires count as a write. A distance measurement takes a few milliseconds, so its two wires show it for half a second.

### A data wire shows the bits that it carries

- **Asked:** 2026-12-25, with a picture of SCK and SDA full of plus signs: "it delivers binaries such as '10110010' so meaning it should be '+-++--+-' alternating charge, can we do it that way? Or their is something better to approach this without stressing the performance."
- **Where:** `sim/engine.py::SimulatorEngine._note_sent` keeps the newest byte of SPI and I2C, and `gui/main_window.py::MainWindow._receive_serial` that of a TX pin. `gui/canvas_items.py::BitTrain` gives each charge the sign of one bit, and `gui/circuit_canvas.py::CircuitScene._data_trains` follows it through a level shifter.
- **Guard:** `selftest/test_wiring.py::check_data_charges`.
- **Ours:** a wire carries far more bits than anybody can see, so the charges are samples: each byte on the wire was really sent, and a charge keeps its sign on the whole way. A clock alternates. One byte is noted per slice and nothing per bit. A second after the last byte the wire shows its level again. Pins that a sketch switches by itself show their level.

### Charge flow follows a button, also over a pull-up or pull-down

- **Asked:** 2026-12-24, "On a pull up/down resistor, the state of charge flow in animation should change whenever button were pressed."
- **Where:** `gui/circuit_canvas.py::CircuitScene._refresh_power_flows`.
- **Guard:** `selftest/test_wiring.py::check_button_flow`.

### A wire keeps its color, whatever flows in it

- **Asked:** 2026-12-24, "For buttons again or anything that was related to change the state: don't ever change the wire color just because the charge was replaced or changed state, preserve the same color as it and then let the charge flow animation tells it all."
- **Where:** `gui/circuit_canvas.py::CircuitScene._refresh_wire_styles`, which looks at `gui/circuit_canvas.py::CircuitScene.nets`: the wiring alone, with every button up.
- **Guard:** `selftest/test_wiring.py::check_button_flow` and `selftest/test_wiring.py::check_rail_colors`.

### Every GPIO pin of the ESP32-C3 takes a wire

- **Asked:** 2026-12-23, with Espressif's picture of the board's pins, "MAKE THE C3 WORKING! Some of the GPIO can't connect wire!"
- **Where:** `sim/esp32.py::ESP_BOARDS`, `gui/esp_session.py` and `esp32-gpio.patch`.
- **Guard:** `selftest/test_esp32.py::check_every_pin`, which wires every pin and lights the board's RGB LED.

### Charge flow stays as it was left

- **Asked:** 2026-12-23, "Add remember state for Charge Flow checkbox even if restart."
- **Where:** `gui/main_window.py::MainWindow._set_charge_flow`, kept in `gui/theme.py::saved_settings`.
- **Guard:** `selftest/test_gui.py::main`.

### A PWM wire shows a square wave

- **Asked:** 2026-12-25, with a picture of a pulse train, "Rework the PWM Sysmbol".
- **Where:** `gui/circuit_canvas.py::CircuitScene.drawForeground`.
- **Guard:** `selftest/test_wiring.py::check_charge_sign_layer`.

### Boards run from a power supply that somebody builds

- **Asked:** 2026-12-25, about an ESP32-S3 that stayed off behind a rectifier, a capacitor and a Zener diode, while an assistant wanted to change this app for it: "please have it also fixed." The same day: "there was no positive on full-wave rectifier".
- **Where:** `sim/pinhub.py::PinHub.feed`, `sim/engine.py::SimulatorEngine._feed` and `sim/power.py::resolve_power`.
- **Guard:** `selftest/test_components.py::test_supply_behind_parts` and `selftest/test_wiring.py::check_alternating_charges`.
- **Ours:** the board loads the supply, so a resistor that is too large leaves it off, and the board says which voltage it gets.
- **Also:** 2026-12-25, "Everytime I interact on other components such as Push Button or even Multimeter, the TFT blinks or throttle." The board behind the rectifier restarted at each click. The same test turns a meter and checks that it runs on. On 2026-12-26, with a picture of 4.56 V at the VIN of an ESP32-S3: "The ESP32-S3 or other MCU cannot be powered this way but NO it should be powered on stable just like this". A board now starts from 4.0 V at its 5V pin, `sim/power.py::BOARD_5V`, and the same test runs every board from 5 V AC.

### A board goes on when USB comes and goes beside another supply

- **Asked:** 2026-12-25, about an ESP32-S3 with a bench supply: "I was trying to have the ESP32-S3 power on and yet it was waiting for some reason? the power was already flowing as you can see, all I did was remove and insert then remove again the USB power." Then about every other board: "Can you investigate the behaviour of other MCU too?"
- **Where:** `sim/power.py::resolve_power`, `sim/engine.py::SimulatorEngine.set_usb_power` and `sim/pinhub.py::PinHub.release`.
- **Guard:** `selftest/test_components.py::test_supply_beside_usb` for every board on every supply pin, `selftest/test_components.py::test_supply_behind_parts`, `selftest/test_parts.py::test_board_power` and `selftest/test_parts.py::test_board_load_meter`.
- **Ours:** a supply that is good enough carries the board also while USB is plugged in, as the diode or switch on a real board lets it. A supply on 3V3 gives no 5 V, so 5 V parts work there only while USB is in. A supply that is too weak leaves the board to USB. Two supplies on two pins are still a conflict, but two boards that share a rail are not. No display goes dark at the change. Hovering "waiting for power" in the toolbar says what is missing.

### The Inspector shows volts, amperes and watts for every part

- **Asked:** 2026-12-25, "Add on inspector how much voltage, amp, and watts does components receive or even the components output."
- **Where:** `sim/metering.py::Currents` and `gui/panels.py::PartsPanel`.
- **Guard:** `selftest/test_components.py::test_multimeter` and `selftest/test_wiring.py::check_multimeter`.
- **Ours:** Receives and Delivers, for boards as well. AC is shown as RMS. PWM and pins that a sketch switches fast are shown as their average, and `selftest/test_components.py::test_fast_signals` holds that.

### Batteries have a type and run down

- **Asked:** 2026-12-30, with a table of zinc-carbon, alkaline, NiMH and lithium for AA and AAA: "I want to add batteries being drained/low-bat to simulate a real-life experience for the user. [...] On config for battery, add the battery type and all and adjust the color accordingly."
- **Where:** `sim/parts/batteries.py::DrainingBattery` and `gui/component_art.py::CELL_COLORS`.
- **Guard:** `selftest/test_new_parts.py::test_draining_batteries`, `selftest/test_wiring.py::check_draining_battery`.
- **Also:** "For the other batteries, make use of these datasheet", with volts and mAh of 9 V and coin types. A range counts by its middle.
- **Ours:** what is left stays after Stop. From 20 % a label says so. See `simulator-solver`.

### The power draw follows what each part does at that moment

- **Asked:** 2026-12-26: "Fix the power draw calculation in my MCU simulator", which read 596.4 mA with all four relays on, "make current depend on each component's state" and "Supply: power = voltage x total current; show live and peak current, and warn if demand exceeds the limit." Their figures: 71.4 mA for a relay's coil and 5 mA for its lights while it is on and 0 when off, 160 mA and 1.3 A at the start for the gearmotor, 100 mA and 1 A for the DC motor, about 100 ms from one to the other, 50 mA for an Uno, 80 mA for a 20x4 I2C LCD with its backlight, 5 mA for an ATtiny85, and (volts - 2.0 V) / resistance for an LED. "These are typical estimates, so make them editable component properties."
- **Where:** the properties of `sim/parts/motors.py::MotorPart`, `sim/parts/motors.py::RelayPart` and `sim/parts/displays.py::I2cLcdPart`, `sim/power.py::BOARD_AMPS` with `sim/engine.py::SimulatorEngine.board_draw`, and `sim/parts/integrated.py::DCSupply`.
- **Guard:** `selftest/test_new_parts.py::test_power_draw`, which holds the three totals of their circuit: about 135 mA with the relays off, 0.71 A with all on, and a peak of 2.75 A when all switch on together.
- **Ours:** a board has its own current in the Inspector, and the project keeps it only when it differs from the usual one. An I2C LCD takes 1 mA for each character. The peak counts from Play, and the warning stays for 1.5 s, because a motor starts in a tenth of a second.
