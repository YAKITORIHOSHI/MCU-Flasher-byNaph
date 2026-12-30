---
name: simulator-look-rules
description: The owner's own decisions about how the parts of MCU Simulator look, such as their pictures, their names, black ICs, the legs of an LED, servos and coils, each with their words, the code and the test that holds it. Read before drawing or changing the picture of any part, and add new decisions about looks here.
---

# What the owner decided about the looks of parts

This is a part of `simulator-user-rules`. What a part does is in `simulator-part-rules`, and the line around a chosen part in `simulator-map-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### Every picture of a part is a file in one folder

- **Asked:** 2026-12-26, "Replace everything here with the current ones we have '.../src/assets/simulator_models' this will be the folder for all components assets for Simulator."
- **Where:** `../src/assets/simulator_models/COMPONENTS`, read by `gui/canvas_items.py::picture`, `gui/canvas_items.py::_component_svg` and `gui/component_art.py`.
- **Guard:** `selftest/test_uno_sketch.py::check_component_pictures`.
- **Ours:** what changes with a value, such as the bands of a resistor, is a place to fill in within its file. Light, digits and pointers are painted over the picture.

### The name of a part reads like a name

- **Asked:** 2026-12-26, about "Ultrasonic PING))) 3 pins" on a card of Components: "WHAT'S WITH THAT NAME?"
- **Where:** `sim/parts/base.py::Part.LABEL`. That sensor is now "Ultrasonic 3-pin".
- **Guard:** `selftest/test_uno_sketch.py::check_component_pictures` refuses a name with odd signs.

### Every IC is black

- **Asked:** 2026-12-27, with a picture of the logic gates and digital ICs in dark grey: "Redefine all IC by turning them into black".
- **Where:** the drawings in `../src/assets/simulator_models/COMPONENTS/INTEGRATED-CIRCUITS`, and the chip on the Uno's own drawing.
- **Guard:** `selftest/test_uno_sketch.py::check_black_chips`.
- **Ours:** near black with a faint shine at the top, so the notch and the white print stay readable. Qt draws no SVG filters, and the grain that was meant to darken them came out as grey, so a drawing uses plain colors and gradients alone.

### An LED has one longer leg, the anode

- **Asked:** 2026-12-27, with a picture of an LED whose legs were the same: "Rework LED, there should have a longer pin".
- **Where:** `sim/parts/basic.py::LedPart` has the size, `../src/assets/simulator_models/COMPONENTS/BASIC` the drawings and `gui/canvas_items.py::LedItem` the light. `gui/schematic.py::_lengthen_legs` keeps older circuits joined as they were.
- **Guard:** `selftest/test_wiring.py::check_led_legs`.
- **Ours:** the anode is one hole longer. Upright in a breadboard its legs reach two rows of holes, one below the other.

### A pressed button looks pushed in

- **Asked:** 2026-12-29, "please rework on push button design - make it look like it was pushed because it was hardly noticeable when pressed."
- **Where:** `../src/assets/simulator_models/COMPONENTS/BASIC`, one picture for each state, and `gui/canvas_items.py::ButtonItem`. The keys of `gui/keypad_items.py::KeypadItem` do the same, from a second picture that has all of them down.
- **Guard:** `selftest/test_wiring.py::check_keypads`, which compares how light the cap is. Look at it too, because it is about looks.
- **Ours:** up, the cap is bright, shines and throws a shadow. Down, it is smaller and dark in the well of its collar, without a shine, and the plate is darker. That also shows on a map that is zoomed out.

### Servos look like the real ones

- **Asked:** 2026-12-27, with a picture of the two servos drawn flat in thick black lines beside newer parts: "Servo visuals are too left behind, optimize it too."
- **Where:** the drawings of the servos in `../src/assets/simulator_models/COMPONENTS`, with the horn as a part of its own that turns.
- **Guard:** `selftest/test_uno_sketch.py::check_servo_horns`. Look at them too, because it is about looks.
- **Ours:** a clear blue SG90 and a black one for 360°, with white nylon horns.

### A NeoPixel is a white square with a round window

- **Asked:** 2026-12-26, with a picture: a white square, four grey pads at its sides, and a round window that shows the chip and its parts.
- **Where:** `gui/light_items.py::NeoPixelItem` with its drawings, and `gui/light_items.py::paint_pixel` for its light.
- **Guard:** `selftest/test_wiring.py::check_added_parts`.

### The inductor looks like what its value needs

- **Asked:** 2026-12-26, with a picture of an inductance of 100 and a list of units from pH to GH, "Please do add indictor too, change appearance depending on the specs."
- **Where:** `sim/parts/inductors.py::InductorPart`, `gui/coil_items.py::InductorItem` and `gui/component_art.py::inductor`.
- **Guard:** `selftest/test_more_parts.py::test_inductor` and `selftest/test_wiring.py::check_added_parts`.
- **Ours:** an air coil below 1 µH, then one with color bands like a resistor, a drum, a ring for more than 1.5 A, and a coil on an iron core from 0.1 H. Its wire is thicker for more current. Cut off without a diode, it makes the high voltage of a real one.

### Resistors, diodes and capacitors look like the real ones

- **Asked:** 2026-12-25, "Please improve the design of Resistors, Diodes, Capacitors."
- **Where:** `gui/component_art.py` and `gui/canvas_items.py::PrintedItem`.
- **Guard:** `selftest/test_wiring.py::check_printed_parts`.
- **Ours:** size, material and print follow the value, such as 104 on a ceramic capacitor of 100 nF and 1N4007 on a diode.

### AA and AAA batteries stand in a case with a switch

- **Asked:** 2026-12-30, with a picture of a case for four: "1.5V AA Battery, this should have an housing and options [...] when they right click on the battery on the simulator they can choose 1 up to 4 batteries [...] but improved with additional feature which is built-in switch."
- **Where:** `sim/parts/batteries.py::PenlightPart`, `gui/part_items.py::BatteryCaseItem` and `gui/component_art.py::battery_case`.
- **Guard:** `selftest/test_new_parts.py::test_batteries`.
- **Also:** 2026-12-30, "I was wondering if we can choose if the batteries arrangement were parallel or series - also do add an triple 1.5V battery as well." So **Batteries** and **Connected in** are lists, in the properties and in the right-click menu.
- **Also:** 2026-12-30, "You did not add the triple A battery!" The "triple 1.5V battery" meant AAA, not three AA cells. It is a part of its own, `sim/parts/batteries.py::TripleAPart`, so that a search for AAA finds it.
- **Also:** 2026-12-30, "add the battery type and all and adjust the color accordingly": alkaline is copper with a black top, zinc-carbon red, NiMH green and lithium blue, `gui/component_art.py::CELL_COLORS`. The case shows the percent that is left once it is below 100. So do the 9 V battery and the coin cell, whose types came the same day: NiCd is yellow, Li-ion violet and LiFePO4 teal. Coin cells have the scale of their diameters, `gui/component_art.py::coin_cell`.
- **Ours:** four in series give 6 V, and in parallel 1.5 V for four times the current. In parallel all cells point the same way, between two metal strips. A click on the switch works it, also in a run, and a trigger key can. Its pins stay in place when the number changes. A battery of an older project is a case with one.
