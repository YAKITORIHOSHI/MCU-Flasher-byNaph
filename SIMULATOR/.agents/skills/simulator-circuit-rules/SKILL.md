---
name: simulator-circuit-rules
description: The owner's own decisions about the map, the schematic, boards, parts, current, power and damage in MCU Simulator, each with their words, the code and the test that holds it. Read before any change to how a circuit behaves, and add new decisions about it here.
---

# What the owner decided about the circuit

This is the second half of `simulator-user-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

## The map, boards and schematic

### The circuit area is an open map without scrollbars

- **Asked:** 2026-12-22, "Remove the scrollbar on the simulator container, make it like an open MAP or Free Map or whatever you call it."
- **Where:** `gui/circuit_canvas.py::CircuitView`, with `gui/circuit_canvas.py::CircuitView.frame_board` behind Fit, and `gui/schematic_editor.py::SchematicViewport` for the same moves in the Schematic tab.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** zoom goes toward the pointer. Fit and the zoom buttons sit in the corner, and a project opens with its whole circuit in view.

### The left button selects, and the middle or right button moves the map

- **Asked:** 2026-12-23, "Mouse was on 'Hand' mode always, it should only do that if user moves/drags the sketch map via click only holding middle mouse button or holding right click on an empty area since hold left click was use for multiple selector."
- **Where:** `gui/circuit_canvas.py::CircuitView.mousePressEvent`.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** a right click without a drag still opens the menu.

### The map has a solid background

- **Asked:** 2026-12-23, "Increase opacity of the simulator background/map into more less transparent and more on solid background."
- **Where:** `gui/circuit_canvas.py::CircuitView.drawBackground`.
- **Guard:** No test yet, because it is about looks. Compare a picture from `selftest/screenshot.py`.

### A new project is empty

- **Asked:** 2026-12-24, "Always start with empty sketch, nothing on the simulator map."
- **Where:** `gui/projects.py::new_project`.
- **Guard:** `selftest/test_projects.py::check_board_folders`.
- **Ours:** a sketch that comes from MCU Flasher still brings its board, because its code needs one.

### A part is taken by its body, and no box marks it

- **Asked:** 2026-12-24, with a picture of a dashed box around a supply, "Remove this select box indicator and just make it move by clicking EXACTLY on the actual body of the components, this applies to all."
- **Where:** `gui/canvas_items.py::PartItem.shape`, `gui/canvas_items.py::BoardItem.shape` and `gui/canvas_items.py::PartItem.body`.
- **Guard:** `selftest/test_wiring.py::check_body_only`.
- **Ours:** a drag from an empty spot still selects several parts. Then each of them gets a thin line along its own outline, so that it is clear what will move or be deleted.

### The names of parts can be hidden

- **Asked:** 2026-12-24, "Add a a toggle where user can hide the components labels, they might have experience won't be needing it but preserve the one on schematic as it is."
- **Where:** `gui/circuit_canvas.py::CircuitScene.set_captions` and `gui/main_window.py::MainWindow._set_captions`.
- **Guard:** `selftest/test_wiring.py::check_labels`.
- **Ours:** the choice is remembered for all projects.

### A circuit can hold several boards of the same kind

- **Asked:** 2026-12-23, "Multiple MCU with the same board should be doable, like for example two UNO R3's."
- **Where:** `gui/circuit_canvas.py::CircuitScene.can_add_board` and `sim/engine.py::SimulatorEngine`.
- **Guard:** `selftest/test_components.py::test_two_unos`.
- **Ours:** eight boards at most.

### USB is plugged in and out on the board itself

- **Asked:** 2026-12-23, "Remove the 'USB Power' on sketch and just make the USB on each MCU interactable."
- **Where:** `gui/canvas_items.py::BoardItem.usb_hit_rect` and `gui/main_window.py::MainWindow._toggle_usb`.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.

### A part's name goes where a person puts it

- **Asked:** 2026-12-23, "The Label for each components were not free and was holding/locking on a wrong place so please optimize and apply appropriate fix."
- **Where:** `gui/canvas_items.py::PartItem._caption_slot` and `gui/circuit_canvas.py::CircuitScene.caption_at`.
- **Guard:** `selftest/test_wiring.py::check_part_names`.
- **Ours:** a name starts on the side without wires, can lie on top of anything, and moves and turns with its part.

### The box around a pin always shows

- **Asked:** 2026-12-23, "when hovering to the pin the box indicator for connection when missing".
- **Where:** `gui/circuit_canvas.py::CircuitScene.pin_at` answers both the hover and the click.
- **Guard:** `selftest/test_wiring.py::check_terminal_hover`.

### No loose piece of wire

- **Asked:** 2026-12-23, with a picture of a short line beside pin 13 that led nowhere: "There was this floating wire."
- **Where:** `gui/canvas_items.py::WireItem` draws the whole wire. A board draws none of it.
- **Guard:** `selftest/test_wiring.py::check_whole_wires`.

### Wires end on the pin holes of every board

- **Asked:** 2026-12-22, "CRITICAL: Please work on the BOARDS svg's, UNO were perfectly fine but other boards were not".
- **Where:** `gui/canvas_items.py::BoardItem._load_esp_pads` puts terminals on the holes that the drawing marks. The Uno's drawing stays as it is.
- **Guard:** `selftest/test_wiring.py::check_board_artwork` and `selftest/test_uno_sketch.py::check_board_art`.

### Wires do not lie on each other, and a crossing has a hop

- **Asked:** 2026-12-24, with a picture of a circuit that the AI wired, "Optimize AI wirings! don't make them overlap each other and where is the hop when wires looks like intersect?"
- **Where:** `gui/wire_routes.py::route_wire` finds a way beside other wires, and `gui/wire_routes.py::_crossing_jumps` draws the hop where two wires cross without a connection, also when both belong to one net. `gui/circuit_canvas.py::CircuitScene._lay_wires` tells it which wires share a pin.
- **Guard:** `selftest/test_wiring.py::check_no_wire_on_another` and `selftest/test_wiring.py::check_flat_crossings`.
- **Ours:** wires that start at the same pin may share its way out. The search has a limit, so on a very crowded map some wires can still share a piece.

### The schematic can be rearranged and rewired, and nothing in it can be deleted

- **Asked:** 2026-12-22, drag wires and components and rotate them, "Without them deleting the component or wire, only movable and rewiring".
- **Where:** `gui/schematic_editor.py::SchematicViewport`, `gui/schematic_view.py::CircuitSchematic` and `gui/main_window.py::MainWindow._rewire_schematic`.
- **Guard:** `selftest/test_wiring.py::check_schematic_editing`.
- **Ours:** rewiring needs a stopped simulation, moving does not. Undo works, and the arrangement is saved with the project.

## Parts, power and damage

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

- **Asked:** 2026-12-23, L in "RED", "power color red indicator for ESP32 too". With two LEDs, one "should blink fast with inconsistent time interval". With three, "Red is the power, the Green is the Write/Transfer(TX), and the Blue is the Read/Receive(RX)". On 2026-12-24: "The blue LED on ESP32-S3 was not lighting up", and "if the ESP32 has only 2 LEDs it should be one for Power and the other one shares with Send/Received so it will blink with incosistent time interval, meaning it might be blinking too fast or light up consistently depending of what is happening."
- **Where:** `gui/canvas_items.py::BOARD_LAMPS`, `sim/light.py::DataLight` and `gui/main_window.py::MainWindow._receive_serial`.
- **Guard:** `selftest/test_lamps.py::main` and `selftest/test_lamps.py::check_board_links`.
- **Ours:** the lights show every serial port of a board, not only the one behind USB. The ESP32-C3 has no second LED but an RGB LED, so that one blinks for the data until the sketch lights it itself. The Uno's TX and RX stay amber. See `simulator-boards`.

### USB gives the Uno 0.5 A and ESP32 boards 2 A, and overloading it makes parts run badly

- **Asked:** 2026-12-22, "the USB power together with each MCU should only 5v@2A", with the real current of LEDs and servos looked up, and later that day "Use 0.5 A on the Uno". When USB is overloaded, "the servo won't run properly due to lack of power" or the LED is "too dim or fluctuating", and the person is led to an external supply.
- **Where:** `sim/power.py::usb_amps`, `sim/usb_rail.py::UsbRail`, `sim/parts/sensors.py::_ServoMotor.load_amps` and `sim/usb_rail.py::UsbRail.alert`.
- **Guard:** `selftest/test_parts.py::test_usb_undervolt` and `selftest/test_wiring.py::check_undervolt`.
- **Ours:** undervolt damages nothing, an Uno carries one servo's start without a warning, its fuse opens after a lasting overload, boards restart when the voltage gets too low, and the warning stands above the board, in the toolbar and in the board's Inspector.

### One scroll step on the DC supply is exactly 0.1

- **Asked:** 2026-12-22, "Scroll Mouse on DC PSU should only increment/decrement exactly +0.1/-0.1".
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

### Charge flow follows a button, also over a pull-up or pull-down

- **Asked:** 2026-12-24, "On a pull up/down resistor, the state of charge flow in animation should change whenever button were pressed."
- **Where:** `gui/circuit_canvas.py::CircuitScene._refresh_power_flows`.
- **Guard:** `selftest/test_wiring.py::check_button_flow`.

### A wire keeps its color, whatever flows in it

- **Asked:** 2026-12-24, "For buttons again or anything that was related to change the state: don't ever change the wire color just because the charge was replaced or changed state, preserve the same color as it and then let the charge flow animation tells it all."
- **Where:** `gui/circuit_canvas.py::CircuitScene._refresh_wire_styles`, which looks at `gui/circuit_canvas.py::CircuitScene.nets`: the wiring alone, with every button up.
- **Guard:** `selftest/test_wiring.py::check_button_flow` and `selftest/test_wiring.py::check_rail_colors`.

### Parts stand in the holes of a breadboard

- **Asked:** 2026-12-24, with a picture of an IC whose legs missed the holes, "We need to rework the alignment for each considering that we have breadboard so that the measurement were balance when it comes to wiring and connector attachements or so." With a picture of a circuit on a breadboard, that it "does not do anything on schematic part even though it should be connected via breadboard."
- **Where:** `gui/wire_routes.py::PITCH` is the distance of two holes for every part, `gui/circuit_canvas.py::CircuitScene._find_joints` plugs pins in, and `gui/circuit_canvas.py::CircuitScene.nets` gives the schematic the same connections.
- **Guard:** `selftest/test_wiring.py::check_breadboard_pitch`, `selftest/test_wiring.py::check_plugged_parts` and `selftest/test_wiring.py::check_older_sizes`.
- **Ours:** a part jumps into the holes next to it, and moves along with its breadboard. An Uno has sockets and a supply has clips, so those two do not plug in. Circuits from before open with more room between the parts, and nothing in them is plugged in by surprise.

### There are diodes of every common type

- **Asked:** 2026-12-24, "Add diodes, aside for LED please include Zener and other types of diodes."
- **Where:** `sim/parts/diodes.py::DIODES` and `gui/canvas_items.py::DiodeItem`.
- **Guard:** `selftest/test_parts.py::test_diodes`.
- **Ours:** 1N4007, 1N4148, 1N5819 Schottky, Zener and TVS. The last two have their voltage in Properties.

### Logic ICs work gate by gate, on their datasheet pins

- **Asked:** 2026-12-23, "The AND/OR IC does not work properly so please give focus on this IC too."
- **Where:** `sim/parts/integrated.py::MODELS` and `sim/parts/integrated.py::LogicIC`.
- **Guard:** `selftest/test_components.py::test_gates`.

### There is an AC supply

- **Asked:** 2026-12-23, "Add AC PSU component."
- **Where:** `sim/parts/integrated.py::ACSupply` and `gui/canvas_items.py::ACSupplyItem`.
- **Guard:** `selftest/test_components.py::test_ac`.
- **Ours:** 0 to 250 V RMS and 1 to 400 Hz, set by the same knobs as the DC supply.

### Every GPIO pin of the ESP32-C3 takes a wire

- **Asked:** 2026-12-23, with Espressif's picture of the board's pins, "MAKE THE C3 WORKING! Some of the GPIO can't connect wire!"
- **Where:** `sim/esp32.py::ESP_BOARDS`, `gui/esp_session.py` and `esp32-gpio.patch`.
- **Guard:** `selftest/test_esp32.py::check_every_pin`, which wires every pin and lights the board's RGB LED.

### Charge flow stays as it was left

- **Asked:** 2026-12-23, "Add remember state for Charge Flow checkbox even if restart."
- **Where:** `gui/main_window.py::MainWindow._set_charge_flow`, kept in `gui/theme.py::saved_settings`.
- **Guard:** `selftest/test_gui.py::main`.
