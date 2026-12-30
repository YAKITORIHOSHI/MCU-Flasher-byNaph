---
name: simulator-wire-rules
description: The owner's own decisions about wires, joints, pins that touch and the schematic in MCU Simulator, each with their words, the code and the test that holds it. Read before any change to how something is connected or how wires are drawn, and add new decisions about it here.
---

# What the owner decided about wires and the schematic

This is a part of `simulator-user-rules`. The map itself is in `simulator-map-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### No loose piece of wire

- **Asked:** 2026-12-23, with a picture of a short line beside pin 13 that led nowhere: "There was this floating wire."
- **Where:** `gui/canvas_items.py::WireItem` draws the whole wire. A board draws none of it.
- **Guard:** `selftest/test_wiring.py::check_whole_wires`.

### Pins that touch are joined without a wire

- **Asked:** 2026-12-27, with a picture of a resistor's leg on an LED's leg: "when the pin of a component touch to another then do please connected already without the wire".
- **Where:** `gui/circuit_canvas.py::CircuitScene._find_contacts` finds them from the positions, and `gui/circuit_canvas.py::CircuitScene._pins_beside` pulls a part that is dropped close by onto the pins of its neighbor.
- **Guard:** `selftest/test_wiring.py::check_touching_pins`.
- **Ours:** a silver dot shows the contact. It works with the pins of a board too. Moving the part away takes the two apart.

### A wire has no outline

- **Asked:** 2026-12-26, "We already agreed there will be no outline on wires unless if it was a connection end-point or joint".
- **Where:** `gui/canvas_items.py::WireItem._paint_trace`. Only its ends and joints have a rim, `gui/canvas_items.py::WireItem._contact_rim`.
- **Guard:** `selftest/test_wiring.py::check_wire_colors`.

### A chosen wire is highlighted as a whole

- **Asked:** 2026-12-26, "Have the highlight of the whole wire when selected only." On 2026-12-27: "for the wires - the higlight was too thick".
- **Where:** `gui/canvas_items.py::WireItem.paint`, a band in the accent color from one end to the other, only a little wider than the wire (`gui/canvas_items.py::WireItem.CHOSEN_WIDTH`).
- **Guard:** `selftest/test_wiring.py::check_round_bends`.
- **Ours:** hovering a wire highlights nothing.

### Every bend of a wire is round

- **Asked:** 2026-12-26, with a picture of a sharp red corner beside a round black one: "Always use curve/rounded on turning/angle for wires".
- **Where:** `gui/wire_routes.py::wire_paths` and `gui/wire_routes.py::CORNER`.
- **Guard:** `selftest/test_wiring.py::check_round_bends`.
- **Ours:** a bend right beside a hop gets a smaller curve, and a wire also bends round under a joint. The schematic keeps its square corners.

### Wires do not lie on each other, and a crossing has a hop

- **Asked:** 2026-12-24, with a picture of a circuit that the AI wired, "Optimize AI wirings! don't make them overlap each other and where is the hop when wires looks like intersect?"
- **Where:** `gui/wire_routes.py::route_wire` finds a way beside other wires, and `gui/wire_routes.py::_crossings` finds the hop where two wires cross without a connection, also when both belong to one net. `gui/circuit_canvas.py::CircuitScene._lay_wires` tells it which wires share a pin.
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

### Hops and charges stay under a part, like their wire

- **Asked:** 2026-12-27, with pictures of hops on the screen of a display: "Visual BUG: The wire hop was on top of the display."
- **Where:** `gui/canvas_items.py::BridgeLayer` lies between the wires and the parts, and `gui/canvas_items.py::WireItem.lie_under` finds the pieces where no charge is drawn.
- **Guard:** `selftest/test_wiring.py::check_hops_under_parts`.
- **Ours:** a long wire is only looked at where the outline of a part can hide it, which keeps Play quick with many wires.

### Add joint gives a wire one more turn

- **Asked:** 2026-12-30, with pictures of a wire like a V and one like a U: "add a feature on righ-click-on-wire, the 'ADD JOINT' so that user can add a turn for wire".
- **Where:** `gui/circuit_canvas.py::CircuitScene._add_bend`.
- **Guard:** `selftest/test_wiring.py::check_added_joint`.
- **Ours:** the turn follows the pointer and lines up with its neighbors until the next click. Escape takes it back. It connects nothing: **Branch from here** does that.

### The schematic stays neat while a person moves things

- **Asked:** 2026-12-30, with a picture of a hop below the wire that it crosses: "It's hard for the user to route the schematic wirings and components and they ending up on using AI to help them and it becomes complicated. The wirings do tend to tanggled up with a little movement and as you can see on the image the hop was actually under the wire it does not make any sense."
- **Where:** `gui/schematic_view.py::CircuitSchematic.settle` and `gui/schematic_view.py::CircuitSchematic.make_way`, with `gui/schematic_layout.py::Layout` for the order of the parts. `gui/schematic_view.py::CircuitSchematic._finish` gives the line at each pin to the hops too.
- **Guard:** `selftest/test_wiring.py::check_schematic_stays_neat`.
- **Ours:** while a part is dragged its wires keep their shape and follow it. When it is let go, only a wire that got onto something, or that has a clearly better way, is laid anew, and so are automatic wires that it now crosses. A wire that a person laid stays, unless a move of its own part brought it onto something else. Automatic wires make way for one that is dragged by hand. Parts in a column stand in the order of the pins they belong to.
