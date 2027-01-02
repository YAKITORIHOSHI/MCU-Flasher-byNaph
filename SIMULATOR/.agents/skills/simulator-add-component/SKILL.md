---
name: simulator-add-component
description: Step by step guide for adding a new part to MCU Simulator, from its behavior class, power and damage to its picture, library card, schematic symbol, Inspector and tests. Use when asked to add a sensor, display, motor, IC or any other component.
---

# Add a component

Read `simulator-components` and `simulator-electrical` first, and `simulator-solver` for a part that conducts. For a logic IC, a row in `sim/parts/integrated.py::MODELS` and its picture may be all you need. Then go to Test.

Start from the part that is most like the new one:

| New part | Copy the shape of |
| --- | --- |
| Lights up | `sim/parts/basic.py::LedPart` |
| Gives an analog voltage | `sim/parts/basic.py::PotPart` |
| Is pressed or switched | `sim/parts/basic.py::ButtonPart` |
| Has several keys | `sim/parts/keypads.py::KeypadPart` |
| Moves with a pulse | `sim/parts/sensors.py::ServoPart` |
| Answers with timed pulses | `sim/parts/sensors.py::Hcsr04Part` |
| Speaks I2C | `sim/parts/displays.py::Ssd1306Part` |

## Steps

1. **Behavior.** Write the class in the fitting file of `sim/parts/` and add it to `sim/parts/base.py::CATALOG` the way its neighbours do. Choose the kind, pin names and property names with care. Projects save them, so they can never change.
2. **Rest.** Nothing may happen while the circuit is off or the part is broken. `sim/parts/base.py::Part.on_clock_reset` must clear every time, angle, picture and reading.
3. **Wiring.** Make it work both directly and through a resistor, and only when its power and ground are really connected. Name the pins that a board reads it from in `sim/parts/base.py::Part.READINGS`, so that the charge flows from them into the board.
4. **Current.** If it draws a current that matters, count it for the DC supply, in `sim/dc_load.py::DCLoad` or `sim/power.py::supply_loads`, and for USB, in `sim/usb_rail.py::UsbRail.demand`. Take the value from a datasheet and add it to the table in the README. Decide what the part does when the voltage sags.
5. **Damage.** Give it a warning level and a damage level in `sim/stress.py::stress_readings`. A `sim/parts/base.py::PoweredPart` already has overvoltage and reverse polarity. The owner wants every part to be breakable.
6. **Picture.** Add a class to `gui/canvas_items.py::PART_ITEM_CLASSES`. Put its pins a whole number of `gui/wire_routes.py::PITCH` apart, so that it fits a breadboard, give it a body that matches the drawing, and name the pins in `gui/canvas_items.py::PIN_NAMES` if the picture uses other names. Its `draw_body` gets a QPainter or the graphics card's `gui/card_painter.py::CardPainter`, so use only calls that both have. `selftest/test_graphics_card.py` tells when one is missing. When its size or its pins follow from a property, call `gui/canvas_items.py::PartItem._take_shape` in its `refresh`, and add it to `selftest/test_wiring.py::check_resized_parts`.
7. **Library.** Add the kind to a group in `gui/component_library.py::CATEGORIES`.
8. **Inspector.** Add its card in `gui/panels.py::PartsPanel._make_card`, with the off text and labels that stay still. Properties come from the property list on their own.
9. **Motion.** If it moves or glows, add it to the animated kinds in `gui/circuit_canvas.py::CircuitScene.add_part`.
10. **Schematic.** Add a letter in `gui/schematic_view.py::_REFERENCES`, and a symbol in `gui/schematic_view.py::_LEAD_ART` or `gui/schematic_view.py::_MODULE_ART` if there is a standard one. Otherwise it gets a labelled box.
11. **Pins page.** If only one of its pins carries a signal, add it to `gui/pins_panel.py::SINGLE_SIGNAL`, so that the page shows only its name.

12. **Trigger keys.** If a person can press or flip it, name its buttons and switches in `gui/canvas_items.py::Keyed.controls`, and what a switch changes in `gui/canvas_items.py::Keyed.flip`.

## Test

Give it a check in `selftest/test_every_part.py`, with the figures of its data sheet: the test fails for a kind without one. Then in `selftest/test_parts.py`, without a window:

- It works when wired correctly, directly and through a resistor.
- It does nothing when power or ground is missing.
- It rests after `sim/engine.py::SimulatorEngine.set_live` switches off, and works again after a second start.
- It breaks when overloaded, stays broken when the voltage drops, and is repaired by a reset.
- The rest of the circuit goes on after it breaks.
- On USB it adds to the load, and on a DC supply it does not.

With a window:

- The card, the picture, every turn by 45° and the mirror image.
- Properties, copy and paste, undo, saving and opening.
- The schematic symbol, and its row on the Pins page.
- Nothing shows before Play. Extend `selftest/test_wiring.py::check_power_and_pins`.
- Look at it in a light and a dark theme.

Then try it with a real sketch and the usual Arduino library for that part.

## Finish

Say in `mcu_simulator/assistant/skills/simulator-parts/SKILL.md` how it is wired in practice, or `selftest/test_assistant.py` fails. Add it to the component table in `README.md`, and to `simulator-components` if it brings something new. Run `selftest/test_skills.py`.
