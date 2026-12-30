---
name: simulator-components
description: The parts of MCU Simulator, such as LEDs, resistors, buttons, servos, sensors, displays, buzzers, logic ICs, breadboards and the DC and AC supplies. Covers how a part is built, its properties, drawing, Inspector card and library card. Read before changing any part.
---

# Components

Each part has one class for how it behaves and one for how it looks. They meet only in `sim/parts/base.py::Part.state`.

## Behavior

`sim/parts/base.py::Part` is the base, and `sim/parts/base.py::CATALOG` lists every kind. `sim/parts/__init__.py::create_part` makes one from its kind.

| Parts | File |
| --- | --- |
| LED, RGB LED, button, potentiometer, resistor, breadboards, both buzzers, photoresistor | `sim/parts/basic.py` |
| Text, images and drawings, the category Label. `sim/parts/base.py::Part.ONLY_WORDS` keeps them out of the Inspector, the lists, the schematic and the way of wires | `sim/parts/notes.py`, `gui/note_items.py`, `gui/drawing_tools.py` |
| Diodes: rectifier, signal, Schottky, Zener, TVS | `sim/parts/diodes.py` |
| Servo, 360° servo, DHT11, DHT22, HC-SR04 | `sim/parts/sensors.py` |
| Capacitors: ceramic, film, electrolytic, tantalum, super | `sim/parts/capacitors.py` |
| OLED, LCD with and without I2C, TFT GMT130 | `sim/parts/displays.py` |
| Multimeter | `sim/parts/meter.py` |
| WiFi router, Bluetooth phone | `sim/parts/wireless.py` |
| DC supply, AC supply, digital ICs, L293D | `sim/parts/integrated.py` |
| Timers 555 and 556, op-amp, comparators, optocoupler, PCF8574, voltage regulators | `sim/parts/analog.py` |
| Slide switch, header, bare photoresistor, flex and force sensor | `sim/parts/basic.py` |
| Three-pin ultrasonic, PIR and gas sensor | `sim/parts/sensors.py` |
| Transistors, MOSFETs | `sim/parts/transistors.py` |
| Batteries, USB cable | `sim/parts/batteries.py` |
| Inductor | `sim/parts/inductors.py` |
| Transformer | `sim/parts/transformers.py` |
| Light bulb, phototransistor, photodiode | `sim/parts/optical.py` |
| NeoPixel, its rings and strips | `sim/parts/neopixels.py` |
| DIP switches, tilt sensor | `sim/parts/switches.py` |
| Membrane keypads, button matrix | `sim/parts/keypads.py` |
| TMP36, soil sensor, MQ gas sensors, IR distance sensor, VL53L1X | `sim/parts/probes.py` |
| Bare relays, stepper motor and its driver, vibration motor | `sim/parts/coils.py` |
| Motors, relays | `sim/parts/motors.py` |
| Seven-segment digit and clock | `sim/parts/segments.py` |
| IR receiver and remote | `sim/parts/infrared.py` |
| Function generator, oscilloscope | `sim/parts/instruments.py` |

What a part can use:

- `KIND` is written into saved projects. Never rename or reuse it.
- `sim/parts/base.py::PropDef` declares a property. It gives the default for old files, the limits for checking a file and the field in Properties, all from one line.
- `sim/parts/base.py::Part.terminals` names the pins. Pin names are saved in projects too.
- `sim/parts/base.py::Part.on_net` runs when a wired net changes, with the time in Uno clock cycles. `on_rewire` runs when wiring changes. `sim/parts/base.py::Part.tick` runs as time passes.
- `sim/parts/base.py::Part.on_clock_reset` must return every time and reading to its start. It runs on Stop, on Reset and when the part breaks. A timer that is left out here causes odd values after the second Play.
- `sim/parts/base.py::PoweredPart` adds VCC and GND, with the lowest and highest supply voltage.

Three rules for a part:

- It rests while the circuit is off and while it is broken.
- Its conducting paths are in `sim/parts/base.py::Part.conductors`, so that it works through resistors as a real one does. See `simulator-electrical`.
- **Errors inside a part are swallowed.** The engine and the hub catch them, so a part with a mistake simply does nothing. Test the class without a window first.

## Looks

- `gui/canvas_items.py::PartItem` is the base item. The parts with a control on the map, the motors, relays, instruments and seven-segment displays are in `gui/part_items.py`. Coils and what they move are in `gui/coil_items.py`, lights in `gui/light_items.py`, keypads in `gui/keypad_items.py`, and switches and sensors with a slider in `gui/probe_items.py`. Each adds itself to `gui/canvas_items.py::PART_ITEM_CLASSES`. That and `gui/canvas_items.py::make_part_item` choose the class.
- Every picture is a file in `../src/assets/simulator_models/COMPONENTS`, one folder for each kind of part. Reuse one before you draw a new one, and never put a drawing into the code. `gui/canvas_items.py::PICTURES` names those that a part shows as they are: the root of such a file tells its pins in `data-pins` and the middle of its light in `data-lens`.
- The library card is painted from the same item, so card and canvas always match. The categories are in `gui/component_library.py::CATEGORIES`. The page has three cards in every row, painted by `gui/component_library.py::_Rows` from one picture for each part, which `gui/component_library.py::_artwork` keeps. Never make a picture for a width: that once froze the app while somebody dragged the panel's edge.
- All parts have one scale: two breadboard holes are `gui/wire_routes.py::PITCH` apart, and so are the pins of every part that fits a breadboard. `gui/canvas_items.py::PartItem.PLUGS` says whether a part does.
- `gui/canvas_items.py::PartItem.body` is the outline of the drawing. A click takes a part by it, and not by the box around it.
- Pin names stay upright when a part is rotated or mirrored. A part has no name or value on the map.
- `gui/canvas_items.py::PartItem.stress_area` says where heat and scorch marks go.
- Parts that move or glow between refreshes have `gui/canvas_items.py::PartItem.ANIMATED`, which puts them in the list that `gui/circuit_canvas.py::CircuitScene.add_part` fills.

## Controls

- `gui/panels.py::PartsPanel._make_card` builds the Inspector card. When the circuit is off it shows `gui/readouts.py::IDLE`, and changing text goes in a `gui/panels.py::SteadyLabel`. A part whose card is one line of words has it in `gui/readouts.py::READOUTS`. The card shows in the Inspector of each board that the part is wired to.
- `gui/panels.py::PropertyDialog` builds itself from the property list.
- Live controls such as a slider, a button or the supply's knobs work while the simulation runs. The wiring does not change then. `sim/parts/base.py::Part.LIVE` names the properties that may change in a run.
- On the map, `gui/canvas_items.py::DialItem` has the knobs, `gui/part_items.py::Trimmed` the small trimmers of a module, and any other place to press or drag comes from `gui/canvas_items.py::PartItem.handle_at`. `gui/circuit_canvas.py::CircuitScene.handle_under` asks for both.
- `gui/canvas_items.py::Keyed.controls` names what a person can press or flip on a part or board, and `gui/canvas_items.py::Keyed.flip` what a press changes on a switch. That is all a new part needs to get trigger keys: its card, the project, the keyboard and `sim key` ask for these two. A name is saved in projects, so it never changes.
- Changes from the window reach a part through `sim/engine.py::SimulatorEngine.set_slider` and `sim/engine.py::SimulatorEngine.press`, which hand them to the engine's own thread.

## Facts about single parts

- **Servos:** `sim/parts/sensors.py::ServoPart` turns pulse width into an angle and `sim/parts/sensors.py::ContinuousServoPart` into a speed. The pulse limits are constants in each class. The positional servo always has 0° to 180°, and older range settings are ignored. On a timer's own PWM they take the real pulse, duty by frequency, below `sim/parts/sensors.py::_ServoMotor.PWM_HZ`, and `selftest/test_components.py::test_hardware_pwm` holds that. Their current and what a low voltage does to them are in `simulator-electrical`.
- **LED, hex display and RGB LED:** all are `sim/parts/basic.py::_LightPart`, and the first two `sim/parts/basic.py::ColoredLight`, whose forward voltage follows the chosen color. Full brightness is what a 220 Ω resistor on 5 V gives, or on 3.3 V for an ESP32 pin. The Inspector shows an RGB LED's mix on the 0 to 255 scale of `analogWrite`, for common cathode and common anode alike.
- **Button:** `sim/parts/basic.py::ButtonPart` has four legs. The two of one side always connect. With only the first side wired it closes that side to ground, because old projects and quick circuits use one wire. `sim/parts/base.py::Part.fixed_connections` are the legs that always connect, and `sim/parts/basic.py::ButtonPart.internal_connections` adds what a press joins. A right click holds it down while the simulation runs.
- **Keypads:** `sim/parts/keypads.py::KeypadPart` joins the row and the column of each key that is down: `key` is the one under the pointer, `pressed` those that the keyboard or an assistant holds, any number of them, and `held` those that a right click keeps down. Its pictures come in pairs, and `gui/keypad_items.py::KeypadItem` shows a piece of the second one for each key that is down. A keypad of another size is a subclass with its keys and pins, a place in `gui/keypad_items.py::GRIDS` and two pictures. How an ESP32 reads one is in `simulator-sketches`.
- **Diodes:** `sim/parts/diodes.py::DiodePart` follows the curve of the maker's SPICE model, `sim/solver/laws.py::junction`. A Zener is a little below its name at a small current, as in its datasheet. `sim/stress.py` knows what each one stands.
- **LED curves:** each color has its forward voltage at 20 mA, and less at a small current. Two colors on one shared resistor do not share the current: the one that needs less volts takes nearly all, so an RGB LED with one resistor shows red.
- **Resistor:** any value inside the limits of the class, with colour bands to three digits. Older names such as 2k2 still open. Its `watts` is one of the ratings that shops sell, and `sim/stress.py` burns it above that. A project without a rating gets 0.25 W.
- **Drawings that follow a value:** `gui/component_art.py` fills the value and the bands into the pictures of resistors, diodes, capacitors and inductors. A resistor grows with its watts, is beige, blue with three digits, or grey from 1 W, and a white block from 5 W. `gui/canvas_items.py::PrintedItem` shows them.
- **Inductor:** `sim/parts/inductors.py::InductorPart` keeps its current through time and has the resistance of its wire. Switched off without a diode it makes a spike, as a relay's coil and a motor do. How it is made follows from its value, so `gui/coil_items.py::InductorItem` has another drawing, size and place of its pins for each style.
- **Transformer:** `sim/parts/transformers.py::TransformerPart` is a group of coils that share one core. `sim/parts/base.py::Part.TOGETHER` says that its paths belong to one another, so that the solver keeps them in one circuit although no wire joins the two sides. `gui/coil_items.py::TransformerItem` moves the pins with the type.
- **AA and AAA batteries:** `sim/parts/batteries.py::PenlightPart`, and `sim/parts/batteries.py::TripleAPart` with smaller cells, is a case for 1 to 4 cells with a switch, `joined` in series or in parallel. Its size follows from `cells`, and `gui/part_items.py::Resizing` keeps the first pin of such a part, and of the relay board, where it is while the part grows. `gui/canvas_items.py::PartItem.menu_settings` puts a choice into the right-click menu. They run down, see `simulator-solver`.
- **Pictures and drawings:** `sim/parts/notes.py::ImagePart` keeps the pasted file as text, and `sim/parts/notes.py::DrawingPart` one line for each stroke. The property type `data` marks such a text, which no field and no answer to the assistant shows. An eraser is a stroke too, and takes away what came before it. `gui/note_items.py::picture_text` keeps all pictures of a project below `gui/note_items.py::CLOUD_ROOM` together, so give it the ones that are there already.
- **What a part stands:** a newer part names its limits itself in `sim/parts/base.py::Part.strain`, and `sim/stress.py` asks for them. `sim/parts/base.py::Part.HUNGRY` marks one whose current a pin cannot give.
- **Light bulb:** `sim/parts/optical.py::LightBulbPart` has the temperature of its filament, which sets its resistance and its light. Cold it takes about ten times its current.
- **Light sensors:** in `sim/parts/optical.py` the second path lets through what the light frees, and the first one only carries that number to `sim/circuit.py::solve`.
- **NeoPixels:** `sim/parts/neopixels.py::PulseReader` tells a 1 from a 0 by the length of the pulse, as the chip does. On an Uno the edges of a data pin come the short way: `sim/engine.py::SimulatorEngine._pixel_at` finds the part, and `sim/parts/neopixels.py::NeoPixelPart.take_edges` works through them once a slice. `sim/parts/neopixels.py::NeoPixelPart.show` hands what is left to the next one in line. Colours are kept as they are sent, green first.
- **Stepper motor:** `sim/parts/coils.py::Rotor` follows the coils that carry current, and loses steps when they run ahead. 4096 half steps are one turn. The set of motor and driver is a part of its own and needs four wires fewer.
- **MQ gas sensors:** all but the MQ-2 and MQ-214 come from `sim/parts/probes.py::GAS_SERIES`, one row for each with the figures of its data sheet. They share the pins and the drawing of the MQ-2 module.
- **VL53L1X:** `sim/parts/probes.py::Vl53l1xPart` keeps the registers that the libraries write and answers with a reading each time its period has passed. XSHUT at LOW switches it off, and a sketch may give it another address.
- **Motors:** `sim/parts/motors.py::MotorPart` is a winding, its inductance and the voltage that the turning motor makes, so the current is highest at the start and the motor runs on for a moment without power. Its figures follow from the currents in its properties. With no load it gets close to full speed at half the duty cycle, because the current never has time to stop. The picture turns slower than the motor, or the eye would see it stand still.
- **Transistors:** `sim/parts/transistors.py::Transistor` has two paths and one law for both, `sim/solver/laws.py::bipolar` or `sim/solver/laws.py::mosfet`. Take its numbers from the maker's model. The LM317 is one too, with `sim/solver/laws.py::regulator`.
- **L293D and ULN2003:** they lose 1 to 1.4 V at each side, as bipolar outputs do, so a motor on 5 V gets a little over 3 V.
- **Op-amps:** `sim/parts/analog.py::AmplifierIC` has the bandwidth, slew rate and 25 mA of a real one, and its output stays below its plus pin by what the datasheet says.
- **Function generator:** `sim/parts/instruments.py::FunctionGeneratorPart` has 50 Ω, as real ones do. Where a store follows its wave, the solver has the whole wave, `sim/pinhub.py::PinHub.remembers`, at any frequency that its knob has. Elsewhere it plans each step of a slow wave at its exact time and goes through a fast one at a slower pace, with the right mean and peaks.
- **Oscilloscope:** `sim/parts/instruments.py::OscilloscopePart` notes what its inputs did against its own GND clip, with every step of a circuit that charges, and `sim/parts/instruments.py::OscilloscopePart.picture` turns that into the two lines when the window asks.
- **IR remote:** it has no pins. `sim/parts/infrared.py::nec_frame` makes the signal of a key, which reaches every receiver of the circuit.
- **DC and AC supply:** `gui/canvas_items.py::DCSupplyItem` draws the knobs, and `gui/canvas_items.py::ACSupplyItem` changes only what differs. Dragging, scrolling and Properties all set the same property.
- **Logic ICs:** each one is a row in `sim/parts/integrated.py::MODELS`. A new gate chip often needs a row and a picture only. Take its pins from the datasheet: chips with the same number of gates can still have different pins, as the 74HC11 and 74HC4075 do. Flip-flops and counters keep their state in `_bits` and act on an edge in `sim/parts/integrated.py::LogicIC.on_net`. `gui/component_library.py::_chips` sorts every chip into its group of the library.
- **Chips that work with voltages:** they are `sim/parts/analog.py::AnalogIC`. An output that only pulls down is a conductor to GND that `sim/pinhub.py::PinHub.turn` switches. `sim/parts/base.py::Part.watches` names the voltages at which such a chip acts, and it is woken at that very moment, see `simulator-solver`, so a 555 has the frequency of its formula. Above about 2 kHz one oscillator needs more than a processor core, and the circuit falls behind real time.
- **Voltage regulators:** `sim/parts/analog.py::Regulator` hands on the current that it takes in, turns the rest into heat, and rests above 150 °C. Its terminals are VCC, GND and V+, because boards and modules look for these names.
- **Displays:** they speak the real protocols: SSD1306 over I2C, HD44780 in 4 or 8 bit mode, the PCF8574 of an I2C LCD in front of it, and ST7789 or ILI9341 over SPI for the TFTs. On an Uno, I2C needs its SDA and SCL. The bytes of a TFT wait in `sim/parts/displays.py::TftPart.waiting` until DC, RES or the supply changes. `sim/parts/displays.py::TftPart.spi_bytes` copies pixels a line at a time, so keep Python out of the single pixel.
- **SPI:** a device is a `sim/spi.py::SpiDevice`. It answers with `peek` before it sees the byte that comes in with `take`, because on the wire both go at once. A part names its devices in `spi_devices`, so the touch TFT has three: screen, touch and card. Each reads its bits from the wires, and `sim/spi.py::SpiBus` hands over whole bytes of the hardware SPI as long as every wire of the bus ends at a device or a level shifter that only repeats a level. That is fifty times faster. Anything else on the wires, such as an oscilloscope, brings the bits back.
- **SD card:** `sim/parts/storage.py::SdCard` speaks the commands of an SDHC card in SPI mode. `sim/parts/storage.py::CardSlot` gives a part its three properties and opens the file with the first power. `sim/card_image.py::CardImage` is that file: the sectors as far as something was written, so it grows with use, with a FAT32 volume made when it is new. The folder is `sim/part_files.py::PartFiles.folder` until the person chooses another: the project's own, or the reserve `sim/card_image.py::default_folder` before the first save. Its `.gitignore` keeps the cards out of the repository.
- **Touch TFT:** `sim/parts/touch_display.py::TouchTftPart` is a `sim/parts/displays.py::TftPart` with the ILI9341's commands and registers. `sim/parts/touch_display.py::TouchChip` is its XPT2046. A press on the glass reaches `set_touch`, and `gui/storage_items.py::TouchTftItem.LETS_GO` ends it with the press.
- **ESP32 boards:** single pins arrive too seldom for a fast signal. `sim/parts/base.py::Part.ESP_BUS` names the bus that reaches a part anyway, see `simulator-sketches`. A part that has none says in its card that it needs an Uno, through `sim/parts/base.py::Part.beyond_esp`.
- **Capacitors:** `sim/transient.py::Charging` moves their charge. A type is a subclass with its own unit, resistance and rating.
- **Multimeter:** `sim/parts/meter.py::MultimeterPart` has the sockets V, COM and 10A. On A and W, 10A and COM are one piece of wire, so `sim/metering.py` works the current out.
- **Router and phone:** they have no pins. The phone is 180 by 340 and searches all the time while the circuit runs. Their state lives in `sim/esp_link.py::Air`, and a new view of it replaces the old one.
- **Breadboards:** each layout is a subclass of `sim/parts/basic.py::BreadboardPart` that changes columns and rails.

## Checks

`selftest/test_parts.py`, `selftest/test_components.py`, `selftest/test_chips.py`, `selftest/test_new_parts.py` and `selftest/test_more_parts.py` for behavior, `selftest/test_uno_sketch.py::check_component_pictures` for pictures, `selftest/test_uno_sketch.py::check_property_menus` for Properties, `selftest/test_wiring.py::check_component_library` for the library.

To add a part, follow `simulator-add-component`.
