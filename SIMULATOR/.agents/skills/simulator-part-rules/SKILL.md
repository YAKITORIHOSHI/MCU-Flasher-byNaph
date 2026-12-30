---
name: simulator-part-rules
description: The owner's own decisions about the parts of MCU Simulator, such as resistors, LEDs, buttons, diodes, capacitors, ICs, breadboards, the AC supply and the multimeter, each with their words, the code and the test that holds it. Read before any change to a part, and add new decisions about parts here.
---

# What the owner decided about parts

This is a part of `simulator-user-rules`. How parts look is in `simulator-look-rules`. Current, power and damage are in `simulator-circuit-rules`, displays and the radio in `simulator-device-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### One scroll step on a knob is exactly 0.1

- **Asked:** 2026-12-22, "Scroll Mouse on DC PSU should only increment/decrement exactly +0.1/-0.1". On 2026-12-25 for the knobs "of any components", when the AC supply still moved by 1 V and 1 Hz: "it should have +0.1/-0.1".
- **Where:** `gui/canvas_items.py::DialItem.scroll_setting` and `gui/canvas_items.py::DialItem.SCROLL_STEP`.
- **Guard:** `selftest/test_wiring.py::check_supply_controls`.

### Each part works the way the real one does

- **Asked:** 2026-12-23, "Make each component work as intended one-by-one."
- **Where:** `sim/parts/`, one class for each part.
- **Guard:** `selftest/test_components.py::main`, where a real Uno program drives each of them.

### There is one LED and one hex display, whose color and data are set in Properties

- **Asked:** 2026-12-26, "Rework Hex Display and LED, they can can place the default one and then use properties to configure the color and along with the specs of it all", with a table of ten colors: wavelength, forward voltage, and the resistor for about 10 mA at 5 V.
- **Where:** `sim/parts/basic.py::LED_TYPES` is that table, `sim/parts/basic.py::ColoredLight` has the properties, and `sim/parts/base.py::Part.follow` brings the usual wavelength and voltage along with a color.
- **Guard:** `selftest/test_new_parts.py::test_led_colors`.
- **Ours:** the voltage changes the current, and "Highest current" is where the LED begins to suffer. An LED of 3 or 5 mm. Infrared shows only a faint violet, as a phone's camera sees it. Pink and purple share one row of the table. A project from before keeps its color and gets that color's usual data.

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

### Keypads and a matrix of sixteen buttons

- **Asked:** 2026-12-29, with pictures of a 4x3 and a 4x4 membrane keypad and of sixteen buttons S1 to S16 on a green board, all with their pins named: "You forgot to add these component".
- **Where:** `sim/parts/keypads.py::KEYPADS` and `gui/keypad_items.py::KeypadItem`.
- **Guard:** `selftest/test_more_parts.py::test_keypads`, `selftest/test_wiring.py::check_keypads`, and `selftest/test_esp32.py::check_keypad` for the ESP32 boards.
- **Ours:** the pins have the order of the pictures. There are no diodes in them, so three keys held at the corners of a rectangle also press the fourth, as on a real one. A right click keeps a key down, as with the pushbutton, so several can be down at once. Setup brings the library Keypad 3.1.1, 32 kB, because nearly every sketch for a keypad includes it: `bootstrap.py::KEYPAD`.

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

### The library has the well-known chips, timers included

- **Asked:** 2026-12-25, "Now focus on all IC after, have this included and working as intended" with a list, "Some of this already existing and working, those IC that not yet included please add them." Then: "Add timer ICs."
- **Where:** `sim/parts/integrated.py::MODELS`, `sim/parts/analog.py::ANALOG_MODELS`, `sim/parts/analog.py::REGULATORS` and `gui/component_library.py::_chips`.
- **Guard:** `selftest/test_chips.py::main` and `selftest/test_wiring.py::check_component_library`.
- **Ours:** the list is 741, 555, 556, LM339, LM393, 4N35, L293D, thirteen gates, 74HC73, 74, 75, 93, 283, 595 and 4017, CD4511, PCF8574, LM7805 and LD1117V33. The library groups them as logic gates, digital, timer, and analog and driver ICs, with the regulators under Power. The 741 runs from one supply here.

### Voltage regulators from 5 to 24 V, and an adjustable one

- **Asked:** 2026-12-26, with a table of the L7805, L7806, L7812, L7815 and L7824 in a TO-220 case for 1.5 A, 35 V at the input and 40 V for the L7824: "and please do find the adjustable one". On 2026-12-29: "does the 9v regulator has been added?"
- **Where:** `sim/parts/analog.py::REGULATORS` and `sim/parts/transistors.py::Lm317Part`.
- **Guard:** `selftest/test_new_parts.py::test_regulators`.
- **Ours:** the adjustable one is the LM317. The LD1117V33 stays for 3.3 V. The one for 9 V is the L7809 of the same row, for up to 35 V.

### NPN, PNP and MOSFET

- **Asked:** 2026-12-26, "Additionally, add npn and pnp transistor and mosfet."
- **Where:** `sim/parts/transistors.py`.
- **Guard:** `selftest/test_new_parts.py::test_transistors`.
- **Ours:** 2N2222, 2N2907, IRLZ44N and IRF9540N, which open as far as their base current or gate voltage tells.

### Power parts: Darlington, small MOSFETs and bare relays

- **Asked:** 2026-12-26, "I want these:" with a list of NPN, PNP, small signal and power MOSFETs of both kinds, TIP120, a relay SPDT and one DPDT, two regulators and an H-bridge.
- **Where:** `sim/parts/transistors.py::TRANSISTORS` and `sim/parts/coils.py::BARE_RELAYS`.
- **Guard:** `selftest/test_more_parts.py::test_power_switches`.
- **Ours:** the small ones are the 2N7000 and the BS250. The coil of a bare relay needs a transistor, and breaks a pin that feeds it.

### More switches, sensors and lights

- **Asked:** 2026-12-26, "Vibration Motor with Vibration animation, Ambient Light Sensor [Phototransistor], Photodiode, DIP Switch DPST(Red 1 Switch)|SPST x4(Blue x4 Switches)| SPST x6 (RED x6 Switches), Tilt Sensor, Temperature Sensor(Sliding Bar), and Soil Sensor(Sliding Bar too)." Then "IR Sensor (Distance Sensor) and a ToF = Time-Of-Flight sensor VL53L1X. TAKE NOTE THAT THIS CAN DETECT MORE ACCURATE AND FURTHER", and a picture with a light bulb, NeoPixels, rings of 12, 16 and 24 and strips of 4 to 20.
- **Where:** `sim/parts/optical.py`, `sim/parts/switches.py`, `sim/parts/probes.py`, `sim/parts/neopixels.py` and `sim/parts/coils.py::VibrationMotorPart`.
- **Guard:** `selftest/test_more_parts.py::main` and `selftest/test_wiring.py::check_added_parts`.
- **Ours:** the temperature sensor is a TMP36 and the IR one a GP2Y0A21, which sees 10 to 80 cm with a few percent of error. The VL53L1X sees 4 to 400 cm to the millimetre.

### The whole MQ series of gas sensors

- **Asked:** 2026-12-26, "This is the GAS SENSOR SERIES SO ADD IT TOO", with a picture of the MQ-2 to 9, 131, 135 to 138 and 214.
- **Where:** `sim/parts/probes.py::GAS_SERIES` and `sim/parts/probes.py::Mq214Part`.
- **Guard:** `selftest/test_more_parts.py::test_gas`.
- **Ours:** each has the curve of its main gas. The MQ-214 is the bare can, so its heater and its load resistor are wired as with a real one.

### The stepper motor and its driver, singly and as one

- **Asked:** 2026-12-26, with a photo of a 28BYJ-48 and its green ULN2003 board, "Add these two separately and grouped so meaning two types."
- **Where:** `sim/parts/coils.py::STEPPERS`.
- **Guard:** `selftest/test_more_parts.py::test_steppers`.
- **Ours:** the plug of the motor lines up with the socket of the driver. The set has the plug in already.

### The buzzer shows what it does, and there is a cut USB cable

- **Asked:** 2026-12-26, "I need a buzzer too, it does not need to produce sound but have it animated when triggered. I need this too, maybe user wants to use the MCU Simulator to create their blueprints right?" with a USB-A cable whose four wires are bare, and its symbol.
- **Where:** `gui/coil_items.py::BuzzerItem`, `sim/parts/batteries.py::UsbCablePart` and `gui/schematic_view.py`.
- **Guard:** `selftest/test_wiring.py::check_added_parts` and `selftest/test_more_parts.py::test_usb_cable`.
- **Ours:** the buzzer trembles and waves leave it, closer together for a higher tone. The cable gives 5 V and 0.5 A, as if its plug were in a computer.

### The active and the passive buzzer are two components

- **Asked:** 2026-12-27, "Add Components: Active and Passive BUZZERS".
- **Where:** `sim/parts/basic.py::BUZZERS` and `gui/coil_items.py::BuzzerItem`.
- **Guard:** `selftest/test_wiring.py::check_buzzers` and `selftest/test_parts.py::main`.
- **Ours:** the passive one shows its green board and needs `tone()`. The active one has a white label and its own tone. It was one part with a type before, and `gui/schematic.py::_read_parts` opens those projects with the right one.

### Words can stand anywhere on the map

- **Asked:** 2026-12-27, "Add a 'TEXT' on component just in case user wants to add notes or labels into something on simulator right?"
- **Where:** `sim/parts/notes.py::TextPart`, `gui/note_items.py::TextItem` and `gui/panels.py::NoteField`.
- **Guard:** `selftest/test_wiring.py::check_text`.
- **Ours:** it is under Basic. The cursor is in its words as soon as it is placed and after a double click, and they change on the map while somebody types, also during a simulation. It lies over everything, wires pass below it, and it is saved, copied and printed like a part, but belongs to no circuit.

### Motors, resistive sensors, displays, batteries and relays

- **Asked:** 2026-12-26, with a picture: "Add these DC Motor, Hobby Gearmotor, Photoresistor(the sliding should be present when only slected too). Also improved the design." Then: "Add the 3 Pin Ultrasonic Sensor too" and "MORE: Add Slide Switch, 7-Segment Hex Display and 7-Segment Clock Display, 9v & 1.5v & a Coin Cell 3V battery, IR Sensor and IR Remote, Flex and Force Sensor, 8-Pin Header, Gas Sensor, and a Relay Module & 4 to 16 Relay Channel(Confugurable)."
- **Where:** `sim/parts/motors.py`, `sim/parts/sensors.py`, `sim/parts/segments.py`, `sim/parts/batteries.py`, `sim/parts/infrared.py`, `sim/parts/basic.py` and `gui/part_items.py`.
- **Guard:** `selftest/test_new_parts.py::main`, and `selftest/test_wiring.py::check_new_instruments` for the relay board's channels.
- **Also:** 2026-12-30, "For relay, the drop down must be starting from 2 up to 16 and instead of 2 rows we should follow the actual real-life with max 8 rows before having the second row." So **Channels** is a list, `sim/parts/motors.py::RelayBoardPart` puts up to eight relays into one row, and the ninth begins a second one.
- **Ours:** the pictures of other simulators only say what is meant. Every drawing is our own. The hex display is one digit with a pin for each segment, and the sketch or a decoder gives it 0 to F.

### Every relay shows its lights, and says what they are

- **Asked:** 2026-12-26, with a picture of the plain relay board beside the module with PWR and ON: "Rework the design of the relays, improve it further especially with the one with channels that does not have Power Indicators(LED)"
- **Where:** `gui/part_items.py::RelayItem`, `gui/part_items.py::RelayBoardItem`. Their pictures are in the folder RELAYS.
- **Guard:** `selftest/test_new_parts.py::test_relays`, and `selftest/test_wiring.py::check_new_instruments` for the channels.
- **Ours:** a red light for the supply and a green one for each coil, with its name printed beside it. The jumper sits on H or L, as Properties say.

### The trimmers of a module can be turned

- **Asked:** 2026-12-26, "Make the Potentiometer on I2C_LCD interactable to adjust the contrast and same for gas sensor and I was wondering why does motion sensor does not having it? I though it has 2 of that."
- **Where:** `gui/part_items.py::Trimmed`, with the place of each trimmer in `gui/part_items.py::Trimmed.TRIMMERS`.
- **Guard:** `selftest/test_wiring.py::check_trimmers`, `selftest/test_components.py::test_display_pins` and `selftest/test_new_parts.py::main`.
- **Ours:** a real HC-SR501 has two, S for how far it sees and T for how long its output stays HIGH, so the motion sensor got both. Near its low end the contrast shows every empty cell as a block, and near its high end nothing, as on a real LCD.

### An oscilloscope and a function generator, as an attempt

- **Asked:** 2026-12-26, "THIS IS JUST AN ATTEMPT BUT I WANT TO ADD AN OSCILLOSCOPE TOGETHER WITH FUNCTIONAL GENERATOR", with a picture: 1 Hz to 1 MHz, 0 to 10 V, -5 to +5 V, square, sine and triangle, an ON switch, a red and a black jack.
- **Where:** `sim/parts/instruments.py`, `gui/part_items.py::GeneratorItem` and `gui/part_items.py::ScopeItem`.
- **Guard:** `selftest/test_new_parts.py::test_instruments` and `selftest/test_wiring.py::check_new_instruments`.
- **Ours:** the oscilloscope has two channels and shows what the wires do, except the bytes of I2C and SPI hardware, which reach a display without their wires.

### There is an AC supply, and its charges change sides

- **Asked:** 2026-12-23, "Add AC PSU component." On 2026-12-25: "it should be alternating + and - charge with repect to frequency and all."
- **Where:** `sim/parts/integrated.py::ACSupply`, `gui/canvas_items.py::ACSupplyItem` and `gui/circuit_canvas.py::CircuitScene._refresh_power_flows`.
- **Guard:** `selftest/test_components.py::test_ac` and `selftest/test_wiring.py::check_alternating_charges`.
- **Ours:** 0 to 250 V RMS and 1 to 400 Hz, set by the same knobs as the DC supply. The markers on L and N show opposite signs, trade them with each half wave and move back and forth. Above a few hertz the eye cannot follow, so the picture runs slower there.

### Capacitors hold a charge, and step up a voltage together with diodes

- **Asked:** 2026-12-25, "The circuit simulator should have knowledge on step-up when diode and capacitor comes together - with that said add the well known type of capacitors on the components."
- **Where:** `sim/transient.py::Charging`, `sim/pinhub.py::PinHub` and `sim/parts/capacitors.py::CAPACITORS`.
- **Guard:** `selftest/test_components.py::test_capacitors`.
- **Ours:** ceramic, film, electrolytic, tantalum and supercapacitor, with a rating that breaks them and a polarity where the real one has it. Coils came on 2026-12-26, see the inductor.

### Resistors have a power rating

- **Asked:** 2026-12-25, "for resistors - they should have specs for watts right? Like 0.5 or even 4watts resistor, please do add that."
- **Where:** `sim/parts/basic.py::ResistorPart` and `sim/stress.py`.
- **Guard:** `selftest/test_parts.py::test_passive_stress`.
- **Ours:** 0.125 to 50 W in the sizes that shops sell, with 0.25 W as the usual one.

### There is a multimeter with a rotary switch

- **Asked:** 2026-12-25, "add a multimeter that can calculat voltage, amphere, watts with rotary switch on which should use. Reading should be real-time and accurate."
- **Where:** `sim/parts/meter.py::MultimeterPart`, `sim/metering.py::Currents.meter` and `gui/canvas_items.py::MultimeterItem`.
- **Guard:** `selftest/test_components.py::test_multimeter` and `selftest/test_wiring.py::check_multimeter`.
- **Ours:** a click or a scroll on the knob turns it, also while the circuit runs. V has 10 MΩ. A and W go in line with the load, as on a bench.

### There is a transformer

- **Asked:** 2026-12-30, "Additional Components: - Transformer", with pictures of the symbols for air, iron, laminated and ferrite cores, dots, step-up, step-down, isolation, center tap, autotransformer, a mains adapter, a flyback converter and a yellow taped transformer.
- **Where:** `sim/parts/transformers.py::TransformerPart`, `gui/coil_items.py::TransformerItem` and `gui/component_art.py::transformer`.
- **Guard:** `selftest/test_more_parts.py::test_transformer`, `selftest/test_wiring.py::check_transformer_charges` and `selftest/test_wiring.py::check_transformer_symbols`.
- **Ours:** one part with a type, a core, dots, both voltages, a power and an inductance. The numbers of the windings follow from the voltages, and in the Schematic the one for the lower voltage has fewer turns, as in the pictures. An autotransformer has one winding, so its dots cannot be inverted. Too much power burns it, and so does a battery across its primary.
