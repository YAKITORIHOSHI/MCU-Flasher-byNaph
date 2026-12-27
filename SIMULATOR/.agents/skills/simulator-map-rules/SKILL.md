---
name: simulator-map-rules
description: The owner's own decisions about the map, the boards on it, wires and the schematic in MCU Simulator, each with their words, the code and the test that holds it. Read before any change to what is drawn or dragged, and add new decisions about it here.
---

# What the owner decided about the map

This is a part of `simulator-user-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### The circuit area is an open map without scrollbars

- **Asked:** 2026-12-22, "Remove the scrollbar on the simulator container, make it like an open MAP or Free Map or whatever you call it."
- **Where:** `gui/circuit_canvas.py::CircuitView`, with `gui/circuit_canvas.py::CircuitView.frame_board` behind Fit, and `gui/schematic_editor.py::SchematicViewport` for the same moves in the Schematic tab.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** zoom goes toward the pointer. Fit and the zoom buttons sit in the corner, and a project opens with its whole circuit in view.

### Fit fills the view with the circuit

- **Asked:** 2026-12-25, with a picture of a circuit with much empty space around it, "please make it even closer there was so much space around - live the word of it, make FIT view."
- **Where:** `gui/circuit_canvas.py::CircuitView.frame_board` and `gui/circuit_canvas.py::CircuitView.drawn_rect`, which leaves out the room that items keep for labels.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** it stops at four times the natural size, so that a single LED does not fill the window.

### Capture copies a picture of the circuit

- **Asked:** 2026-12-26, "On '-', '+', and 'Fix' below please do add 'Capture' this will just capture the simulator on a Fix view so that I can paste it on AI."
- **Where:** `gui/circuit_canvas.py::CircuitView.capture` and `gui/circuit_canvas.py::CircuitView.whole_picture`, which `sim screenshot circuit` uses too.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** it shows what Fit shows, up to 2400 pixels wide, without the outline of what is chosen, and leaves the view as it is.

### The left button selects, and the middle or right button moves the map

- **Asked:** 2026-12-23, "Mouse was on 'Hand' mode always, it should only do that if user moves/drags the sketch map via click only holding middle mouse button or holding right click on an empty area since hold left click was use for multiple selector."
- **Where:** `gui/circuit_canvas.py::CircuitView.mousePressEvent`.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** a right click without a drag still opens the menu.

### A click on an empty place lets go of the chosen part

- **Asked:** 2026-12-25, "when a component has been selected the users cannot unselect them by clicking on an empty space/area."
- **Where:** `gui/circuit_canvas.py::CircuitView.mousePressEvent`.
- **Guard:** `selftest/test_wiring.py::check_multimeter`.
- **Ours:** it holds while the circuit runs too, where nothing can be moved.

### The map has a solid background

- **Asked:** 2026-12-23, "Increase opacity of the simulator background/map into more less transparent and more on solid background."
- **Where:** `gui/circuit_canvas.py::CircuitView.drawBackground`.
- **Guard:** No test yet, because it is about looks. Compare a picture from `selftest/screenshot.py`.

### A new project is empty

- **Asked:** 2026-12-24, "Always start with empty sketch, nothing on the simulator map."
- **Where:** `gui/projects.py::new_project`.
- **Guard:** `selftest/test_projects.py::check_board_folders`.
- **Ours:** a sketch that comes from MCU Flasher still brings its board, because its code needs one.

### A part is taken by its body, and a chosen one has its outline drawn

- **Asked:** 2026-12-24, with a picture of a dashed box around a supply, "Remove this select box indicator and just make it move by clicking EXACTLY on the actual body of the components, this applies to all." On 2026-12-25: "When also selected, just make the component outlined/highlighted".
- **Where:** `gui/canvas_items.py::PartItem.shape`, `gui/canvas_items.py::BoardItem.shape` and `gui/canvas_items.py::PartItem.body`.
- **Guard:** `selftest/test_wiring.py::check_body_only` and `selftest/test_wiring.py::check_bare_map`.
- **Ours:** the line follows the drawing of the part and not a box around it.

### The map shows parts without names, values or readings

- **Asked:** 2026-12-25, "For every component, remove the name label and component indicator - let the user monitor it via inspector", "therefore just remove the show and hide label checkbox." This replaces the rules of 2026-12-23 and 2026-12-24 about where a name goes and how to hide it.
- **Where:** `gui/canvas_items.py::PartItem.paint` draws the part alone. The Inspector, the Schematic and the Components table have the names and values.
- **Guard:** `selftest/test_wiring.py::check_bare_map`.
- **Ours:** what a real part shows stays: a display, the scale of a supply or a meter, the ring of a held button, the heat of an overload. Hovering a part gives its name.

### What a sensor meets is set on the map, while the sensor is chosen

- **Asked:** 2026-12-26, with pictures of a cone before an ultrasonic sensor, a ball to drag and a line of text such as 96.0in / 243.8cm: "the behavior for this will not show that cone or detection indicator if it was not selected - can modify the detection even if during simulation." For the PIR: "Same as ultrasonic but this just detects motion. Don't copy the design have it much improved." For the photoresistor: "the sliding should be present when only selected too." And: "Add show control checkbox, this will show the sliding for photoresistor or even the map detection for both sonic and PIR."
- **Where:** `gui/part_items.py::Controlled` decides when it shows, `gui/part_items.py::FieldItem` draws a field with its target, `gui/part_items.py::SliderControl` a slider, and `gui/panels.py::PartsPanel._add_show_control` the checkbox.
- **Guard:** `selftest/test_wiring.py::check_sensor_controls`.
- **Ours:** the field is green and gives the distance in inches and centimeters while the sensor sees its target, and red without a distance while it does not. This text is the one reading on the map. The controls lie above everything else, and none of them is printed.

### Knobs, switches and keys work with the pointer

- **Asked:** 2026-12-26, "Rework the design of potentiometer and improve it, and please make it interactable."
- **Where:** `gui/canvas_items.py::DialItem` for everything with knobs, `gui/part_items.py::PotItem`, `gui/part_items.py::SlideSwitchItem` and `gui/part_items.py::RemoteItem`.
- **Guard:** `selftest/test_wiring.py::check_new_instruments`.

### A circuit can hold several boards of the same kind

- **Asked:** 2026-12-23, "Multiple MCU with the same board should be doable, like for example two UNO R3's."
- **Where:** `gui/circuit_canvas.py::CircuitScene.can_add_board` and `sim/engine.py::SimulatorEngine`.
- **Guard:** `selftest/test_components.py::test_two_unos`.
- **Ours:** eight boards at most.

### USB is plugged in and out on the board itself

- **Asked:** 2026-12-23, "Remove the 'USB Power' on sketch and just make the USB on each MCU interactable."
- **Where:** `gui/canvas_items.py::BoardItem.usb_hit_rect` and `gui/main_window.py::MainWindow._toggle_usb`.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins` and `selftest/test_wiring.py::check_board_controls`.
- **Ours:** two quick clicks are two clicks, and it also works on a board that stands on a breadboard.

### The reset button of every board can be pressed

- **Asked:** 2026-12-25, "ESP32 MCU's rst buttons shoult and must be interactable."
- **Where:** `gui/canvas_items.py::RESET_BUTTONS`, `gui/circuit_canvas.py::CircuitScene.board_control_at` and `gui/main_window.py::MainWindow._hold_board_reset`.
- **Guard:** `selftest/test_wiring.py::check_board_controls`, and `selftest/test_esp32.py::check_qemu` with the real emulator.
- **Ours:** the board stands still while the button is down and starts its sketch when it comes up. It repairs nothing, and the other boards and the circuit go on. BOOT has no function.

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

### Modules have their real size, and their pins fit the holes

- **Asked:** 2026-12-25, "Rework the Display OLED SSD1306, please improve the design. Rework on ULTRASONIC SENSOR too. [...] they might have the wrong size to make it work aligned for wirings and such."
- **Where:** `gui/canvas_items.py::ModuleItem.ART` has the drawing and the pins of the DHT11, the HC-SR04 and the OLED. One unit of the drawing is one unit of the map.
- **Guard:** `selftest/test_wiring.py::check_breadboard_pitch` for the pins, and `selftest/test_wiring.py::check_older_sizes` for old projects.
- **Ours:** the OLED is the common module of 0.96 inch with GND, VCC, SCL and SDA in a row. Its pins were elsewhere before, so `gui/schematic.py::_replace_old_pins` gives an older project wires to the holes that its OLED stood in.

### Pins that touch are joined without a wire

- **Asked:** 2026-12-27, with a picture of a resistor's leg on an LED's leg: "when the pin of a component touch to another then do please connected already without the wire".
- **Where:** `gui/circuit_canvas.py::CircuitScene._find_contacts` finds them from the positions, and `gui/circuit_canvas.py::CircuitScene._pins_beside` pulls a part that is dropped close by onto the pins of its neighbor.
- **Guard:** `selftest/test_wiring.py::check_touching_pins`.
- **Ours:** a silver dot shows the contact. It works with the pins of a board too. Moving the part away takes the two apart.

### A pin is where its drawn leg ends

- **Asked:** 2026-12-26, with a picture of a wire that ended inside the hex display: "Why does the connecting pin of the hex display were actually inside?"
- **Where:** `gui/canvas_items.py::ModuleItem` has the pins of each drawing.
- **Guard:** `selftest/test_uno_sketch.py::check_legs_reach_pins`.
- **Ours:** the display became longer for it. One that stood in a breadboard of an older project gets wires to the holes that it stood in, by `gui/schematic.py::_replace_old_pins`.

### A wire has no outline

- **Asked:** 2026-12-26, "We already agreed there will be no outline on wires unless if it was a connection end-point or joint".
- **Where:** `gui/canvas_items.py::WireItem._paint_trace`. Only its ends and joints have a rim, `gui/canvas_items.py::WireItem._contact_rim`.
- **Guard:** `selftest/test_wiring.py::check_wire_colors`.

### A chosen wire is highlighted as a whole

- **Asked:** 2026-12-26, "Have the highlight of the whole wire when selected only."
- **Where:** `gui/canvas_items.py::WireItem.paint`, a band in the accent color from one end to the other.
- **Guard:** `selftest/test_wiring.py::check_round_bends`.
- **Ours:** hovering a wire highlights nothing.

### Every bend of a wire is round

- **Asked:** 2026-12-26, with a picture of a sharp red corner beside a round black one: "Always use curve/rounded on turning/angle for wires".
- **Where:** `gui/wire_routes.py::wire_paths` and `gui/wire_routes.py::CORNER`.
- **Guard:** `selftest/test_wiring.py::check_round_bends`.
- **Ours:** a bend right beside a hop gets a smaller curve, and a wire also bends round under a joint. The schematic keeps its square corners.

### Wires do not lie on each other, and a crossing has a hop

- **Asked:** 2026-12-24, with a picture of a circuit that the AI wired, "Optimize AI wirings! don't make them overlap each other and where is the hop when wires looks like intersect?"
- **Where:** `gui/wire_routes.py::route_wire` finds a way beside other wires, and `gui/wire_routes.py::_crossing_jumps` draws the hop where two wires cross without a connection, also when both belong to one net. `gui/circuit_canvas.py::CircuitScene._lay_wires` tells it which wires share a pin.
- **Guard:** `selftest/test_wiring.py::check_no_wire_on_another` and `selftest/test_wiring.py::check_flat_crossings`.
- **Ours:** wires that start at the same pin may share its way out. The search has a limit, so on a very crowded map some wires can still share a piece.

### A double-click on a wire starts another wire there

- **Asked:** 2026-12-25, "When user double click on a certain point a wire create a joint connection and let them connect the other end where they want it."
- **Where:** `gui/circuit_canvas.py::CircuitScene.mouseDoubleClickEvent` and `gui/circuit_canvas.py::CircuitScene._begin_wire`.
- **Guard:** `selftest/test_wiring.py::check_joints`.
- **Ours:** the joint is made together with the new wire, so Escape leaves nothing behind. A double-click on a joint starts one more wire from it.

### A joint slides along its wire

- **Asked:** 2026-12-25, with a picture of a joint on a wire, "let the user move this joint connection across the line of the wire."
- **Where:** `gui/circuit_canvas.py::CircuitScene._slide_joint`, with `gui/wire_routes.py::slide_along` and `gui/wire_routes.py::follow_joint`.
- **Guard:** `selftest/test_wiring.py::check_joints`.
- **Ours:** the wire keeps its line, the branch follows, and the joint stops before the next pin or joint. A ring under the pointer shows that it can be taken.

### A part turns by 45°

- **Asked:** 2026-12-25, "The components can ratate diagonally now; Example: 45-Degrees tilt."
- **Where:** `gui/canvas_items.py::PartItem._bend_legs`, `gui/canvas_items.py::PartItem.fits_holes` and `gui/circuit_canvas.py::CircuitScene._rotate_part`.
- **Guard:** `selftest/test_wiring.py::check_slanted_parts` and `selftest/test_wiring.py::check_terminal_alignment`.
- **Ours:** wires stay square, so the pins of a slanted part bend to the grid. A part with two leads can stand slanted in a breadboard, and a stiff row of pins cannot, as in real life. A breadboard turns by 90°, boards do not turn, and the symbols of the schematic keep to 90°.

### The schematic always flows from left to right

- **Asked:** 2026-12-27, with a picture of 31 parts in one tall column: "Rework the schematic, it should always flow landscape and not vertically." And: "Auto Arrange on Schematic was messed up."
- **Where:** `gui/schematic_layout.py::Layout` finds the places: supplies and regulators left of the board, its loads right of it, several boards beside each other. `gui/schematic_layout.py::LANDSCAPE` is how much wider than tall a drawing is at least.
- **Guard:** `selftest/test_wiring.py::check_schematic_landscape`.
- **Ours:** power and ground go by wire to a pin that is near and by a mark elsewhere, a ground sign or a tag such as 5V, because their wires hid the signals. See `gui/schematic_view.py::CircuitSchematic._extend`. The Uno has its power pins on the left. An arrangement from before that is taller than wide is laid out anew once, when its project opens. What a person arranges by hand after that stays.

### The schematic can be rearranged and rewired, and nothing in it can be deleted

- **Asked:** 2026-12-22, drag wires and components and rotate them, "Without them deleting the component or wire, only movable and rewiring".
- **Where:** `gui/schematic_editor.py::SchematicViewport`, `gui/schematic_view.py::CircuitSchematic` and `gui/main_window.py::MainWindow._rewire_schematic`.
- **Guard:** `selftest/test_wiring.py::check_schematic_editing`.
- **Ours:** rewiring needs a stopped simulation, moving does not. Undo works, and the arrangement is saved with the project.

### The AI can see and rearrange the schematic and the map

- **Asked:** 2026-12-25, "Add skills and authority for AI to rework the schematic wiring part, they should be able to see it and re-arrange the wirings and the components placement or alignment."
- **Where:** `gui/assistant_commands.py::Commands.do_schematic`, `gui/assistant_commands.py::Commands.do_route`, `gui/assistant_commands.py::Commands.do_align` and the assistant's own skill in `assistant/skills/simulator-schematic`.
- **Guard:** `selftest/test_assistant.py::check_session`.
- **Ours:** it reads the drawing as text, with every overlap and crossing named, and looks at a picture. It cannot delete anything in the schematic either.
- **Also:** 2026-12-26, with a picture of many crossing wires: "Improve AI Skills again for wiring and placements, AI can rearrange the components for neat wiring planning." So `assistant/skills/simulator-circuit` starts with a plan for the places, `gui/assistant_commands.py::Commands.do_layout` names every crossing of the map, and `gui/assistant_commands.py::Commands.do_arrange` finds better places for the loose parts. `gui/map_layout.py::Arranger` tries some ways, lets the router draw each, and keeps the one that crosses least. Held by `selftest/test_wiring.py::check_map_layout`.

### The ATtiny is a component of its own

- **Asked:** 2026-12-25, "Rework the ATtiny too, they might have the wrong size to make it work aligned for wirings and such." Then: "it's time to include this on Components, please work on it and make it work as intended. Add it to required download on bootstrap because for sure this one also requires toolchains or resources to work."
- **Where:** `sim/avr/attiny.py::ATtiny`, `gui/canvas_items.py::BoardItem._load_chip_pads`, `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` and `bootstrap.py::prepare_avr`.
- **Guard:** `selftest/test_attiny.py`, `selftest/test_wiring.py::check_chip_artwork`, `selftest/test_uno_sketch.py::check_attiny` and `selftest/test_bootstrap.py::test_compilers_without_arduinos_clock`.
- **Ours:** it is placed from Boards and needs a supply at VCC. It runs at 16 MHz from its PLL, the setting to choose on a real chip too.

### The micro:bit comes alone and with its breakout

- **Asked:** 2026-12-26, "Add 'micro:bit' MCU (Standalone) and 'micro:bit' MCU (with Breakout):", with a picture of both.
- **Where:** `sim/boards.py::CHIP_BOARDS`, `sim/arm/nrf51.py::MicroBit`, `gui/canvas_items.py::BoardItem._load_microbit_pads`, `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` and `bootstrap.py::prepare_microbit`.
- **Guard:** `selftest/test_microbit.py` and `selftest/test_wiring.py::check_microbit_art`.
- **Ours:** both run Arduino sketches on an emulated nRF51822, the chip of version 1. Alone, wires fit on 0, 1, 2, 3V and GND. The breakout has every pin, and prints the ones that the board uses itself in gray, as in the picture. The display lights and the buttons A and B can be pressed.

### An ATtiny gets its program from an Uno, and has no Sketch or Serial page

- **Asked:** 2026-12-25, "remove Serial TAB for ATtiny MCU's. More on to that, can we remove the Sketch too for ATtiny? I am sure that that MCU should receive its code uploaded from anothe MCU which is UNO R3 board - to be direct I want the simulator works like how to configure or how ATtiny MCU really works in real life application."
- **Where:** `sim/isp.py::ChipLoader` and `sim/isp.py::Upload`, `sim/engine.py::SimulatorEngine.program_chip`, `gui/chip_programming.py::ChipPage` and `gui/chip_programming.py::ChipUploads`.
- **Guard:** `selftest/test_attiny.py::check_programming` and `selftest/test_uno_sketch.py::check_attiny`.
- **Ours:** the Uno runs Arduino's own ArduinoISP sketch, and the bytes really go over the wires, so wrong wiring fails as on a bench. The chip has a Program page with the steps, and its sketch is written at the Uno, under "Upload to". It keeps its program in the project. An ATtiny in an older project gets its sketch on Play once more, as it did then. Fuses are set to 16 MHz already.
