---
name: simulator-wiring
description: The circuit canvas and the Schematic tab of MCU Simulator. Covers placing, moving, wire routing, junctions, breadboards, colors, charge markers, schematic symbols, rearranging and rewiring. Read before changing anything drawn or dragged.
---

# Canvas and schematic

Both views show one circuit. The canvas owns the parts and wires. The schematic is drawn from the same nets and keeps only its own arrangement.

## The canvas

- `gui/circuit_canvas.py::CircuitScene` holds boards, parts, wires and junctions. `gui/circuit_canvas.py::CircuitView` moves and zooms the map.
- Everything snaps to the grid in `gui/wire_routes.py::GRID`. Terminals must be on it, or straight wires get a kink.
- `gui/circuit_canvas.py::CircuitScene.wire` makes a connection and `gui/circuit_canvas.py::CircuitScene.rewire` moves one. `gui/circuit_canvas.py::CircuitScene.engine_wires` gives the engine its list. Change the circuit through these, so undo, saving and the engine stay in step.
- A part whose pins meet the holes of a breadboard is plugged in. `gui/circuit_canvas.py::CircuitScene._find_joints` finds these places from the positions alone, so they are never saved. `gui/circuit_canvas.py::CircuitScene._onto_holes` pulls a part that is dropped into the nearest holes, and a breadboard takes its parts along.
- Pins of two parts on one spot are joined as well, and `gui/circuit_canvas.py::CircuitScene._joints` holds both kinds. `gui/circuit_canvas.py::CircuitScene.in_holes` gives only those in a breadboard.
- A part turns in steps of `gui/canvas_items.py::PartItem.TURN`. At 45° its pins would miss the grid, so `gui/canvas_items.py::PartItem._bend_legs` leads each one to the next place on it, and the drawing gets short legs to there. Read a pin's place from `gui/canvas_items.py::PartItem.pads`, never from the drawing. `gui/canvas_items.py::PartItem.fits_holes` says whether it can stand in a breadboard that way.
- `gui/circuit_canvas.py::CircuitScene.nets` lists what is wired together, through breadboards too and with every button up. Colors and the schematic use it. What the engine measures can differ while a button is down.
- The circuit can be edited only while the simulation is stopped or paused. See `gui/circuit_canvas.py::CircuitScene.set_editable`.

The canvas is an open map. This is an owner's rule, so never bring back a scrollbar or an edge.

- The view has a huge fixed area, `gui/circuit_canvas.py::MAP_REACH`, and hides its scrollbars. The loader in `gui/schematic.py` accepts positions a little beyond it, so whatever can be placed can also be saved and opened. Change both together.
- The middle button moves the map from anywhere, and the right button moves it from an empty spot. The left button on an empty spot selects. A right click without a drag opens the menu. See `gui/circuit_canvas.py::CircuitView.mousePressEvent`.
- The hand shows only while the map moves. Everywhere else the pointer is an arrow, or what the thing under it needs.
- `gui/circuit_canvas.py::CircuitView.drawBackground` draws the grid for the zoom of the moment. It runs for every small repaint, so keep it cheap. A breadboard has hundreds of holes, so `gui/canvas_items.py::BreadboardItem` lets Qt keep its finished picture.
- `gui/circuit_canvas.py::CircuitView.frame_board` is Fit. It looks at boards, parts and wires, wherever they are, and fills the view with them.

`gui/map_layout.py::Tangle` counts what is untidy on the map: crossings of two nets' wires, wires over a part and parts on top of each other. `gui/map_layout.py::Arranger` moves loose parts to better places for the assistant's `arrange`. It leads the wires of a joint straight from pin to pin, because a joint would hold them where they were.

What a person can count on:

- A wire stays attached when its part moves, turns or is mirrored.
- Bends placed by hand stay, also those of `gui/circuit_canvas.py::CircuitScene.lead_wire`. Automatic wires find a new way around parts after a drop, if the drop reaches them.
- A double-click on a wire leads another one away from there, and a joint can be dragged along its wire. `gui/circuit_canvas.py::CircuitScene._line_through` picks the two wires that are one line, `gui/wire_routes.py::slide_along` keeps the joint on it, and `gui/wire_routes.py::follow_joint` takes the branch along.
- A crossing is not a connection. It is drawn as a bridge, also between two wires of one net. A junction is a connection and has a dot.
- Supply nets are red and ground nets are black unless the person picks a color. Signals and buttons never change a wire's color. Only the charge markers show what flows.
- Charge markers follow the wire and show the PWM value. The person can hide them.
- A click takes a part by its drawing, and an empty corner beside it is free. A chosen part has its outline drawn.
- The canvas has no names and no readings. The Inspector, the schematic and the Components table have them. This is an owner's rule.
- The pin with a box around it is the one that a click wires, also while a wire is being drawn.

One place decides what the pointer is on, so that the picture and the click agree:

- `gui/circuit_canvas.py::CircuitScene.pin_at` finds the pin. Right on a pin, the pin wins. Beside it, a wire does. Never let an item find its own pin under the pointer: Qt tells only the topmost item, and none while a wire is drawn.
- `gui/circuit_canvas.py::CircuitScene.drawForeground` draws the pin box, the pin's name and the charge markers above everything else. The bridges are in `gui/canvas_items.py::BridgeLayer`, over the wires and under the parts, and a charge under a part is left out. A PWM wire has a square wave, and the two sides of an AC supply trade + and −.
- Projects from before can hold the place of a name. `gui/schematic.py` reads it and drops it.
- Wires lie over the boards and under the parts. A wire draws all of itself from pin to pin, so nothing else may draw a piece of one.

A circuit that an assistant made can have hundreds of wires, so `gui/circuit_canvas.py::CircuitScene._lay_wires` works out only what a change reaches:

- While the pointer moves something, `moving` keeps it to the wires that move. Joints are looked for, and the other wires asked, when it rests.
- After an edit `gui/wire_routes.py::Nearby` compares the map with `gui/wire_routes.py::Settled`, from the edit before. A wire keeps its way when nothing came onto it and no body went that may have made it longer. Wires that cross it or share a pin with it do not count, nor do wires that went. Otherwise one moved chip laid three quarters of a large circuit anew. `fresh` leads them all anew, as `arrange` does.
- `gui/wire_routes.py::WirePaths` draws again only the wires that moved and those that they cross or join. The result is the same as from the start, which `selftest/test_wiring.py::check_moving_in_a_large_circuit` compares.
- Which pieces lie under a part is worked out when a charge first moves there, `gui/canvas_items.py::WireItem.hidden`. Nothing asks for it in a stopped circuit.
- Reading a circuit sets `resting` until all parts are there, so the wires are laid once and not after each part.

Routing is in `gui/wire_routes.py`. `gui/wire_routes.py::route_wire` finds the path and the cost constants above it decide between short, straight and uncrossed. A piece on top of a wire from another pin counts more than any length or bend, and then `gui/wire_routes.py::_clear_detour` looks for a way around. It runs for every wire that a drop reaches, so keep it fast. `gui/wire_routes.py::SEARCH_STEPS` limits that search for the whole map: circuits with 10 to 24 wires take 3 to 100 ms, and 230 random wires about two seconds.

## The schematic

- `gui/schematic_view.py::CircuitSchematic` turns nets into symbols and wires. `gui/schematic_editor.py::SchematicViewport` handles the mouse. `gui/schematic_routes.py` keeps the lines square and attached.
- A large drawing takes seconds. `gui/main_window.py::MainWindow._refresh_schematic` draws it again only when `gui/schematic_view.py::drawn_from` changed, so add there whatever a symbol newly shows. From `gui/schematic_view.py::CROWDED` joined pins on, each wire compares two ways instead of eight, which reads as well and takes half the time.
- `gui/schematic_layout.py` places the symbols, always wider than tall. `gui/schematic_layout.py::_Group` lays out a board with its parts for several column heights and keeps the one with the shortest wires.
- A net of a supply or of ground can be in pieces. A `gui/schematic_routes.py::Link` with `mark` ends at a ground sign or a tag with the net's name, and starts a piece that no wire joins to the others. Only one net has the ground sign, `gui/schematic_view.py::CircuitSchematic._mark` draws tags for any other.
- `gui/schematic_view.py::CircuitSchematic.settle` follows a drag with `gui/schematic_view.py::CircuitSchematic._adapt` alone, which is quick. The tidying waits for the release: `gui/schematic_view.py::CircuitSchematic._untangle` tries the few wires with the most to gain, `gui/schematic_view.py::TRIES`. Laying a whole net of 24 pins anew for one bad wire took 0.3 s, so it lays single wires.
- Moving, turning, mirroring and shifting lines change only the drawing. They work at any time, can be undone and are saved with the project.
- Dragging a wire's end to another pin changes the real circuit through `gui/main_window.py::MainWindow._rewire_schematic`, and only while stopped or paused.
- **Nothing in the schematic deletes a part or a wire.** This is an owner's rule, so add no delete key or menu entry there.
- An assistant arranges it with `sim schematic`. `gui/schematic_view.py::CircuitSchematic.lead` takes a wire through chosen corners, and `gui/schematic_view.py::CircuitSchematic.problems` names what overlaps or crosses.
- Symbols come from the electronic symbol set in `../src/assets/simulator_models`. `gui/schematic_view.py::_device_symbol` picks the shape, and a part without one gets a box with its pins.
- References such as R1 or D2 come from `gui/schematic_view.py::_REFERENCES`.
- Print draws the page as vectors, through `gui/printout.py::save_pdf`.
- Wireless parts have no wires, so the schematic leaves them out.
- The Schematic tab moves and zooms like the canvas, also when everything is in view. `gui/schematic_editor.py::SchematicViewport.zoom` does that.
- The base class of the drawing area is in MCU Flasher, in `../main/qt/sketch_tools/wiring_canvas.py`. Change our subclass, not that file.

## Checks

`selftest/test_wiring.py` holds nearly all of it. For moving around see `selftest/test_wiring.py::check_open_map`. For the bare map see `selftest/test_wiring.py::check_bare_map`, and for pins `selftest/test_wiring.py::check_terminal_hover`. `selftest/test_wiring.py::check_whole_wires` edits random circuits and looks for loose ends. For breadboards see `selftest/test_wiring.py::check_plugged_parts` and `selftest/test_wiring.py::check_breadboard_pitch`, and for charge `selftest/test_wiring.py::check_button_flow`. For routing see `selftest/test_wiring.py::check_no_wire_on_another`, `selftest/test_wiring.py::check_short_routes` and `selftest/test_wiring.py::check_manual_routing`, for connections `selftest/test_wiring.py::check_connections`, for colors `selftest/test_wiring.py::check_rail_colors`, and for the schematic `selftest/test_wiring.py::check_schematic_view`, `selftest/test_wiring.py::check_schematic_editing` and `selftest/test_wiring.py::check_schematic_file`.
