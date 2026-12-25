---
name: simulator-circuit-rules
description: The owner's own decisions about parts, current, power and damage in MCU Simulator, each with their words, the code and the test that holds it. Read before any change to how a circuit behaves, and add new decisions about it here.
---

# What the owner decided about the circuit

This is a part of `simulator-user-rules`. The map, the boards on it and the schematic are in `simulator-map-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### Too much voltage breaks the part and the simulation goes on

- **Asked:** 2026-12-22, overvoltage must not stop the simulation. The Uno's IC breaks instead, and "Do it on every component".
- **Where:** `sim/power.py::BoardPower` keeps an overdriven board running, `sim/engine.py::SimulatorEngine.advance_stress` breaks it after a while, and `sim/engine.py::SimulatorEngine.run_idle` keeps the rest moving.
- **Guard:** `selftest/test_parts.py::test_damage_isolation`, `selftest/test_parts.py::test_supply_stress` and `selftest/test_gui.py::main`.
- **Ours:** the time until a part breaks, shorter for a bigger overload.

### Show a warning only while a part burns, and no label on a broken part

- **Asked:** 2026-12-22, "don't put the label on the overloaded/damage components just add warning if the component was burning before it actually breaks".
- **Where:** `gui/circuit_canvas.py::CircuitScene.refresh_stress` shows the badge, and `gui/damage_art.py::StressMarks` draws the heat and then the scorch marks.
- **Guard:** `selftest/test_gui.py::main`.
- **Ours:** the toolbar counts burned out parts, and hovering the badge gives the measured value.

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
- **Ours:** Pause keeps the picture as it is, and the supply's knobs can be set while stopped.

### Boards have a red power light, and TX and RX lights that work

- **Asked:** 2026-12-23, L in "RED", "power color red indicator for ESP32 too". With two LEDs, one "should blink fast with inconsistent time interval". With three, "Red is the power, the Green is the Write/Transfer(TX), and the Blue is the Read/Receive(RX)". On 2026-12-24: "The blue LED on ESP32-S3 was not lighting up", and "if the ESP32 has only 2 LEDs it should be one for Power and the other one shares with Send/Received so it will blink with incosistent time interval, meaning it might be blinking too fast or light up consistently depending of what is happening." On 2026-12-25: "UNO R3 RX and TX does not light up red and not working properly."
- **Where:** `gui/canvas_items.py::BOARD_LAMPS`, `sim/light.py::DataLight` and `gui/main_window.py::MainWindow._receive_serial`.
- **Guard:** `selftest/test_lamps.py::main` and `selftest/test_lamps.py::check_board_links`.
- **Ours:** the lights show every serial port of a board, not only the one behind USB. The ESP32-C3 has no second LED but an RGB LED, so that one blinks for the data until the sketch lights it itself. The Uno's TX and RX are red. See `simulator-boards`.

### USB gives the Uno 0.5 A and ESP32 boards 2 A, and overloading it makes parts run badly

- **Asked:** 2026-12-22, "the USB power together with each MCU should only 5v@2A", with the real current of LEDs and servos looked up, and later that day "Use 0.5 A on the Uno". When USB is overloaded, "the servo won't run properly due to lack of power" or the LED is "too dim or fluctuating", and the person is led to an external supply.
- **Where:** `sim/power.py::usb_amps`, `sim/usb_rail.py::UsbRail`, `sim/parts/sensors.py::_ServoMotor.load_amps` and `sim/usb_rail.py::UsbRail.alert`.
- **Guard:** `selftest/test_parts.py::test_usb_undervolt` and `selftest/test_wiring.py::check_undervolt`.
- **Ours:** undervolt damages nothing, an Uno carries one servo's start without a warning, its fuse opens after a lasting overload, boards restart when the voltage gets too low, and the warning stands above the board, in the toolbar and in the board's Inspector.

### One scroll step on a knob is exactly 0.1

- **Asked:** 2026-12-22, "Scroll Mouse on DC PSU should only increment/decrement exactly +0.1/-0.1". On 2026-12-25 for the knobs "of any components", when the AC supply still moved by 1 V and 1 Hz: "it should have +0.1/-0.1".
- **Where:** `gui/canvas_items.py::DCSupplyItem.scroll_setting` and `gui/canvas_items.py::DCSupplyItem.SCROLL_STEP`.
- **Guard:** `selftest/test_wiring.py::check_supply_controls`.

### Each part works the way the real one does

- **Asked:** 2026-12-23, "Make each component work as intended one-by-one."
- **Where:** `sim/parts/`, one class for each part.
- **Guard:** `selftest/test_components.py::main`, where a real Uno program drives each of them.

### Current flows as in a real circuit

- **Asked:** 2026-12-23, "how actual a electricity flows from each component. Pull up and down resistor was not working fine."
- **Where:** `sim/circuit.py::solve` and `sim/pinhub.py::PinHub`.
- **Guard:** `selftest/test_components.py::test_inputs` and `selftest/test_components.py::test_resistors`.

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

### The RGB LED mixes any color from PWM

- **Asked:** 2026-12-23, "Give RGB LED a little focus, because some users are working on it using PWM to adjust and balance a color".
- **Where:** `sim/parts/basic.py::RgbLedPart` and `gui/canvas_items.py::RgbLedItem`.
- **Guard:** `selftest/test_components.py::test_rgb_mix`.
- **Ours:** the Inspector shows the mix as three numbers from 0 to 255.

### The pushbutton has four legs

- **Asked:** 2026-12-23, "Push button does not even work properly and only 2 pins when it should have been 4 pins."
- **Where:** `sim/parts/basic.py::ButtonPart`.
- **Guard:** `selftest/test_components.py::test_inputs`.
- **Ours:** a button with only its first side wired still closes to ground, so older projects keep working.

### A button can be held down with a right click

- **Asked:** 2026-12-24, "button should have an option to hold it even if the user release by right clicking on it during the run of simulation."
- **Where:** `sim/parts/basic.py::ButtonPart.hold`, `sim/engine.py::SimulatorEngine.hold` and `gui/circuit_canvas.py::CircuitScene.contextMenuEvent`.
- **Guard:** `selftest/test_wiring.py::check_button_flow` and `selftest/test_parts.py::test_button_hold`.
- **Ours:** a ring shows that it is held. Another right click, a normal press or Stop lets it up.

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

### Parts stand in the holes of a breadboard

- **Asked:** 2026-12-24, with a picture of an IC whose legs missed the holes, "We need to rework the alignment for each considering that we have breadboard so that the measurement were balance when it comes to wiring and connector attachements or so." With a picture of a circuit on a breadboard, that it "does not do anything on schematic part even though it should be connected via breadboard." On 2026-12-25, with a picture of a 74HC4050 on a breadboard, "maybe it's time to rework the pin of the IC to shoot and place the pin exactly on the Breadboard Sockets/Holes. Please clean those dots, it was messy to look at too."
- **Where:** `gui/wire_routes.py::PITCH` is the distance of two holes for every part, `gui/circuit_canvas.py::CircuitScene._find_joints` plugs pins in, and `gui/circuit_canvas.py::CircuitScene.nets` gives the schematic the same connections. `gui/canvas_items.py::ICItem.art_rect` places the drawing of an IC by its legs.
- **Guard:** `selftest/test_wiring.py::check_breadboard_pitch` with `selftest/test_wiring.py::check_legs`, `selftest/test_wiring.py::check_plugged_parts` and `selftest/test_wiring.py::check_older_sizes`.
- **Ours:** a part jumps into the holes next to it, and moves along with its breadboard. An Uno has sockets and a supply has clips, so those two do not plug in. Circuits from before open with more room between the parts, and nothing in them is plugged in by surprise. A leg that ends in the middle of its hole says that it is plugged in, so nothing is drawn over it.

### There are diodes of every common type

- **Asked:** 2026-12-24, "Add diodes, aside for LED please include Zener and other types of diodes."
- **Where:** `sim/parts/diodes.py::DIODES` and `gui/canvas_items.py::DiodeItem`.
- **Guard:** `selftest/test_parts.py::test_diodes`.
- **Ours:** 1N4007, 1N4148, 1N5819 Schottky, Zener and TVS. The last two have their voltage in Properties.

### Logic ICs work gate by gate, on their datasheet pins

- **Asked:** 2026-12-23, "The AND/OR IC does not work properly so please give focus on this IC too."
- **Where:** `sim/parts/integrated.py::MODELS` and `sim/parts/integrated.py::LogicIC`.
- **Guard:** `selftest/test_components.py::test_gates`.

### There is an AC supply, and its charges change sides

- **Asked:** 2026-12-23, "Add AC PSU component." On 2026-12-25: "it should be alternating + and - charge with repect to frequency and all."
- **Where:** `sim/parts/integrated.py::ACSupply`, `gui/canvas_items.py::ACSupplyItem` and `gui/circuit_canvas.py::CircuitScene._refresh_power_flows`.
- **Guard:** `selftest/test_components.py::test_ac` and `selftest/test_wiring.py::check_alternating_charges`.
- **Ours:** 0 to 250 V RMS and 1 to 400 Hz, set by the same knobs as the DC supply. The markers on L and N show opposite signs, trade them with each half wave and move back and forth. Above a few hertz the eye cannot follow, so the picture runs slower there.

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

### Capacitors hold a charge, and step up a voltage together with diodes

- **Asked:** 2026-12-25, "The circuit simulator should have knowledge on step-up when diode and capacitor comes together - with that said add the well known type of capacitors on the components."
- **Where:** `sim/transient.py::Charging`, `sim/pinhub.py::PinHub` and `sim/parts/capacitors.py::CAPACITORS`.
- **Guard:** `selftest/test_components.py::test_capacitors`.
- **Ours:** ceramic, film, electrolytic, tantalum and supercapacitor, with a rating that breaks them and a polarity where the real one has it. There are no coils.

### Boards run from a power supply that somebody builds

- **Asked:** 2026-12-25, about an ESP32-S3 that stayed off behind a rectifier, a capacitor and a Zener diode, while an assistant wanted to change this app for it: "please have it also fixed." The same day: "there was no positive on full-wave rectifier".
- **Where:** `sim/pinhub.py::PinHub.feed`, `sim/engine.py::SimulatorEngine._feed` and `sim/power.py::resolve_power`.
- **Guard:** `selftest/test_components.py::test_supply_behind_parts` and `selftest/test_wiring.py::check_alternating_charges`.
- **Ours:** the board loads the supply, so a resistor that is too large leaves it off, and the board says which voltage it gets.
- **Also:** 2026-12-25, "Everytime I interact on other components such as Push Button or even Multimeter, the TFT blinks or throttle." The board behind the rectifier restarted at each click. The same test turns a meter and checks that it runs on.

### A board goes on when USB comes and goes beside another supply

- **Asked:** 2026-12-25, about an ESP32-S3 with a bench supply: "I was trying to have the ESP32-S3 power on and yet it was waiting for some reason? the power was already flowing as you can see, all I did was remove and insert then remove again the USB power." Then about every other board: "Can you investigate the behaviour of other MCU too?"
- **Where:** `sim/power.py::resolve_power`, `sim/engine.py::SimulatorEngine.set_usb_power` and `sim/pinhub.py::PinHub.release`.
- **Guard:** `selftest/test_components.py::test_supply_beside_usb` for every board on every supply pin, `selftest/test_components.py::test_supply_behind_parts`, `selftest/test_parts.py::test_board_power` and `selftest/test_parts.py::test_board_load_meter`.
- **Ours:** a supply that is good enough carries the board also while USB is plugged in, as the diode or switch on a real board lets it. A supply on 3V3 gives no 5 V, so 5 V parts work there only while USB is in. A supply that is too weak leaves the board to USB. Two supplies on two pins are still a conflict, but two boards that share a rail are not. No display goes dark at the change. Hovering "waiting for power" in the toolbar says what is missing.

### Resistors have a power rating

- **Asked:** 2026-12-25, "for resistors - they should have specs for watts right? Like 0.5 or even 4watts resistor, please do add that."
- **Where:** `sim/parts/basic.py::ResistorPart` and `sim/stress.py`.
- **Guard:** `selftest/test_parts.py::test_passive_stress`.
- **Ours:** 0.125 to 50 W in the sizes that shops sell, with 0.25 W as the usual one.

### Resistors, diodes and capacitors look like the real ones

- **Asked:** 2026-12-25, "Please improve the design of Resistors, Diodes, Capacitors."
- **Where:** `gui/component_art.py` and `gui/canvas_items.py::PrintedItem`.
- **Guard:** `selftest/test_wiring.py::check_printed_parts`.
- **Ours:** size, material and print follow the value, such as 104 on a ceramic capacitor of 100 nF and 1N4007 on a diode.

### The Inspector shows volts, amperes and watts for every part

- **Asked:** 2026-12-25, "Add on inspector how much voltage, amp, and watts does components receive or even the components output."
- **Where:** `sim/metering.py::Currents` and `gui/panels.py::PartsPanel`.
- **Guard:** `selftest/test_components.py::test_multimeter` and `selftest/test_wiring.py::check_multimeter`.
- **Ours:** Receives and Delivers, for boards as well. AC is shown as RMS. PWM and pins that a sketch switches fast are shown as their average, and `selftest/test_components.py::test_fast_signals` holds that.

### There is a multimeter with a rotary switch

- **Asked:** 2026-12-25, "add a multimeter that can calculat voltage, amphere, watts with rotary switch on which should use. Reading should be real-time and accurate."
- **Where:** `sim/parts/meter.py::MultimeterPart`, `sim/metering.py::Currents.meter` and `gui/canvas_items.py::MultimeterItem`.
- **Guard:** `selftest/test_components.py::test_multimeter` and `selftest/test_wiring.py::check_multimeter`.
- **Ours:** a click or a scroll on the knob turns it, also while the circuit runs. V has 10 MΩ. A and W go in line with the load, as on a bench.
