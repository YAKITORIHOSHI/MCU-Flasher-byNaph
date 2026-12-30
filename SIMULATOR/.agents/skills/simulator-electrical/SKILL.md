---
name: simulator-electrical
description: How MCU Simulator models electricity. Covers nets, stores, the readings of volts, amperes and watts, pull-ups and loose inputs, shorts, supplies, AC, the USB limit and undervolt, the DC supply, current draw, overload, burning, damage and reset. Read before touching sim/pinhub.py, sim/power.py, sim/usb_rail.py, sim/dc_load.py, sim/stress.py or sim/light.py.
---

# The electrical model

The model aims for results a person would recognise from a bench. Every part follows the curve of its datasheet, and capacitors, coils and motors keep a charge, a current or a speed through time. How the numbers come about is in `simulator-solver`. Simplifications are marked in the code with a comment that starts with "shortcut:" and says what a better model would need. Keep that habit, so nobody mistakes an estimate for a fact.

## Nets

- `sim/pinhub.py::PinHub` joins wired terminals into nets and works out one state for each: level, PWM, analog voltage, rail voltage, short or loose. `sim/pinhub.py::PinHub.recompute` holds those rules.
- Two different rails on one net, or a high and a low output together, are a short. A shorted net has no level.
- **A resistor does not join its two nets.** It is one of the paths that a part lists in `sim/parts/base.py::Part.conductors`, as two pins, a resistance and, where a resistance is not enough, a law such as a diode's curve. The solver then works out every net between the things that drive, and each part hears its own current in `sim/parts/base.py::Part.on_current`. A part never searches the wiring itself.
- PWM on a path without a store is solved for each state of its outputs and averaged, so three PWM colors through one shared resistor mix as they do on a bench.
- A terminal is written as an owner and a pin. The first board's pins keep plain names and every later board's pins carry the board's id. Always build the key with `sim/pinhub.py::board_pin`, never by hand.
- Breadboard strips and other fixed joints come from `sim/parts/base.py::Part.internal_connections`.
- Feedback between ICs is settled a limited number of times by `sim/pinhub.py::PinHub.outputs_changed`, so an oscillating circuit cannot freeze the app.

The hub keeps what it solved, because a sketch repeats the same states all the time. `sim/pinhub.py::PinHub._work_out` keeps the result for each set of drivers, and `sim/pinhub.py::PinHub._solve` keeps the voltages and currents for each on and off state, so a fade solves its circuit once and only weighs the two again. New wiring or a new resistance clears both. Whatever else a result depends on must be part of the key, or the circuit shows an old value. A pin that reports the state it already has is skipped in `sim/pinhub.py::PinHub.mcu_update`.

## Stores and time

- Everything without a capacitor, a coil or a motor settles at once and is solved once per change. Joined nets that hold one belong to a `sim/transient.py::Charging`, which follows them through time. How it does that, and how PWM and AC run in it, is in `simulator-solver`.
- A group rests when nothing in it moves any more, and a cycle that repeats itself is not solved again. Keep both, or a circuit with one capacitor costs a whole processor.
- Supplies with grounds of their own can meet in one circuit, as an AC supply does when a bridge's minus is a board's GND. `sim/pinhub.py::PinHub._settle_across` solves all paths between them together, so what leaves a supply also comes back to it.

## Power that comes through other parts

- A board or module also runs from a net behind a diode, a rectifier, a regulator or a resistor. `sim/pinhub.py::PinHub.feed` tells the lowest voltage that such a net kept through its ripple, and `sim/engine.py::SimulatorEngine._feed` decides from it what runs.
- What runs is a load on that net, as large as `sim/engine.py::SimulatorEngine._takes` says, so the voltage sags as on a bench. What is off or burned takes next to nothing.
- The 5V pin starts a board from 4.0 V, `sim/power.py::BOARD_5V`, because the regulators of real boards make 3 V or more from it. An Uno's own pins then drive no higher than that.
- Something that already runs keeps going down to `sim/power.py::KEEPS_RUNNING` of its lowest voltage, or a board would switch on and off with its own load.
- A pressed button or a turned meter builds the nets anew. `sim/pinhub.py::PinHub._paths` carries the last reading of every path over, because a path without a reading counts as 0 V and would restart the board.
- When USB is unplugged, `sim/pinhub.py::PinHub.release` stops driving each supply pin and reads it at once, so a board whose supply is up runs on without a restart, and so does every display on that net. A voltage below `sim/pinhub.py::FEED_STEP` counts as none, or the rest in a capacitor would keep USB away.
- While a rail drives a net, its paths keep no old readings. A capacitor's group that something else drove for a while goes on from now by `sim/transient.py::Charging.wake`, and a group that was replaced no longer answers for its nets. Otherwise a mere reading empties a capacitor, and the board goes off when USB leaves.
- An AC supply takes 40 steps in each cycle. Its limit only needs the two highest ones, `sim/parts/integrated.py::ACSupply`. It once solved all 40 at every small change of its load, and that alone brought a circuit with motors down to a fiftieth of real time.
- A meter takes a short step of an AC cycle as a whole, once it has passed. A look in the middle of a charging pulse once made it read three times too much.
- An AC supply that was just switched on has no reading for every step of its wave yet. Look before you index `sim/pinhub.py::Branch.flows` by the phase. An error there once left a board waiting for power until the app was restarted.
- Before Play there is no voltage yet, and `sim/pinhub.py::PinHub.behind_supply` only tells that a supply is there.

## Volts, amperes and watts

`sim/metering.py::Currents` measures the running circuit for the Inspector and the multimeter. What a resistor, LED, diode or capacitor carries comes from the solver, and what a module draws from its class. The current through anything without resistance follows from what flows in and out of its nets. A circuit that swings is measured over whole periods, as a mean or, for AC, as RMS. A pin that a sketch switches at least twice in 0.1 s is averaged over its last whole cycles by `sim/pinhub.py::Branch.lately`, and slower changes stay sharp. What a chip takes is the sum over its supply pins, with what its outputs give, so an L293D shows both of its supplies: `sim/metering.py::Currents._chip`. The window's own copy of the circuit asks the running one for the current of a regulator through `sim/mirror.py::net_amps`. Parts on different duty cycles share one time grid, `sim/metering.py::Currents._time_grid`.

## Loose inputs

- An input that nothing holds is loose. `sim/pinhub.py::PinHub.loose_volts` lets its voltage wander, and `sim/pinhub.py::PinHub.input_level` turns that into HIGH and LOW in turn, for boards and for the inputs of ICs.
- Anything that holds the net steadies it: a pull-up or pull-down resistor, a pressed button, the internal pull-up or an output. `sim/pinhub.py::HELD_VOLTS` is how little the net may still wander to count as held.
- The app shows no notice about a loose input. See `simulator-circuit-rules`.

## Shorts

- A supply rail wired to its own ground is a short. On a board's main rail it cuts the power and the board goes off, with `sim/power.py::BoardPower.short_alert` as the reason. It comes back when the wire is gone and Play is pressed.
- A shorted output pin carries far more than its rating, so the board burns like any other overload. See `sim/stress.py::PIN_SHORT_AMPS`.

## The circuit is off until Play

`sim/engine.py::SimulatorEngine.set_live` switches the whole circuit. While it is off, every net floats, supplies give nothing and parts rest. The engine starts switched on so that tests can use it directly, and the window switches it off at launch. A part that shows anything must follow `sim/parts/base.py::Part.live`.

## Where power comes from

- `sim/power.py::resolve_power` finds each board's source from USB, enabled DC supplies and the outputs of boards that already have power. A board can feed another board, but a loop cannot start itself.
- A supply on VIN or 5V goes before USB, so plugging USB in or out beside it changes nothing. USB runs the board when that supply is too weak.
- A supply on 3V3 cannot make 5 V, so beside it USB runs the board and its 5V pin. `sim/power.py::BoardPower.held` then keeps the board's own regulator off the 3V3 pin.
- Only two supplies that a person wired to two pins are a conflict. A rail that comes from another board, or a voltage left in a capacitor, is not.
- A part that is switched on or off calls `sim/pinhub.py::PinHub.load_changed` before `sim/pinhub.py::PinHub.outputs_changed`, so a board takes over before a display sees a gap.
- `sim/power.py::input_limits` holds the accepted voltage for each input pin, and `sim/power.py::BoardPower` the result, including the sentence that the person reads.
- Too little voltage leaves a board off with a reason. Too much keeps it running while it burns. See `simulator-circuit-rules`.
- `sim/engine.py::SimulatorEngine.planned_power` says what a board would run from after Play, so the window can explain a stopped circuit.
- A part with VCC and GND both unwired gets the simulator's own supply. Old projects with only a signal wire depend on it. See `sim/pinhub.py::PinHub.supply_voltage`.

## Current

- `sim/pinhub.py::PinHub.amps_out` gives the current that a rail or a pin delivers into the paths on its net.
- `sim/dc_load.py::DCLoad` solves everything that hangs on one bench supply. `sim/power.py::supply_loads` adds the boards as typical loads and each servo's present current.
- **Chips take their own current:** `sim/parts/integrated.py::ICModel` has what each draws at rest, and an op-amp also takes from its plus pin what its output gives.
- The supply obeys its voltage, current and power limits, and reports which one is in charge. It keeps the peak since Play, and `sim/engine.py::SimulatorEngine.overloads` warns while the circuit asks for more. See `sim/dc_load.py::DCLoad.limit` and `sim/parts/integrated.py::DCSupply`.
- `sim/parts/integrated.py::ACSupply` runs through a sine in steps, and its setting is the RMS voltage. It shares no ground with a board until its N lead is wired to that board's GND, so without that wire no current flows between them.
- Board currents are in `sim/power.py::BOARD_AMPS`, and `sim/engine.py::SimulatorEngine.board_draw` puts what somebody set in the Inspector before them. Motors, relay modules and the I2C LCD have their currents as properties. Servo currents are constants in `sim/parts/sensors.py::_ServoMotor`, and `sim/parts/sensors.py::_ServoMotor.load_amps` gives the current of the moment: resting, moving, or much more as it starts or turns around. When you change a value, use a datasheet and list it in `README.md`.

## USB limit and undervolt

The owner set the limits: 0.5 A for the Uno, as its real fuse allows, and 2 A for every ESP32 board. `sim/power.py::usb_amps` holds them.

- `sim/usb_rail.py::UsbRail` is one 5 V net fed by USB. Boards with joined 5 V pins add up their plugs, each with its own limit. Boards that share only GND each have their own supply. `sim/usb_rail.py::usb_rails` finds the groups after each change of wiring.
- **ESP32 boards:** the voltage holds up to the limit. Past it, `sim/usb_rail.py::UsbRail.solve` lowers the voltage until the parts draw no more.
- **An ATtiny** has no USB. It runs from 2.7 to 5.5 V at VCC, its pins give what it gets there, and it burns above 6 V.
- **A micro:bit** makes 3.3 V from USB with its small USB chip, so its 3V pin gives 120 mA at most, `sim/power.py::USB_AMPS`. From a supply of 1.8 to 3.6 V at 3V its pins reach what it gets there, `sim/power.py::logic_high`, and above 3.6 V it burns.
- **The Uno:** its supply is a little soft, so every load costs some voltage. It gives more than its limit for a moment, so one servo can start. A lasting overload heats `sim/usb_rail.py::Fuse`, which cuts the power until it cools.
- One servo starting on an Uno must not raise the warning, because that is normal on a real one. Several starting together must.
- `sim/engine.py::SimulatorEngine._power_step` works this out in small steps, because a servo's start lasts only some hundredths of a second.
- **LEDs** dim with the voltage. The canvas shows the lowest moment, so a short dip is visible as a flicker. See `sim/light.py::LightOutput.lowest_at`.
- **Servos** slow down, then stop, and start again when the voltage is back. See `sim/parts/sensors.py::_ServoMotor.run_motor`.
- **All boards** restart when the voltage falls under `sim/usb_rail.py::UsbRail.reset_volts`, and boot after it has been steady for a moment. Until then they are in `sim/engine.py::SimulatorEngine.browned_out`.
- **Analog readings** of a divider on the same rail stay correct, because the Uno measures against its own supply.
- The warning from `sim/usb_rail.py::UsbRail.alert` stays a little after each dip, so it can be read. It tells the person to use an external supply.

**Undervolt never damages anything**, and it ends by itself when the load is gone. A reset also gives the Uno a cold fuse. Do not mix it with the burning warnings. `sim/engine.py::SimulatorEngine.alerts` joins both only to show them, and the map shows `sim/engine.py::SimulatorEngine.map_alerts`.

A part with its power pins on a DC supply takes nothing from USB. That is the fix the person is led to, with GND joined.

Shown in the Inspector and not taken from USB today, because they draw little: displays, buzzer and sensors. Servos carry no mechanical load. Some timings are estimates and are marked so in the code.

## Overload and damage

1. `sim/stress.py::stress_readings` measures every part and board against two levels, warning and damage.
2. `sim/engine.py::SimulatorEngine.advance_stress` adds up how long a part stays above the damage level. A larger overload breaks it sooner, and it cools when the overload ends.
3. At the end the part's `broken` flag is set, or the board joins `sim/engine.py::SimulatorEngine.damaged_boards`. A broken part conducts nothing and drives nothing. Everything else carries on.
4. Only a reset repairs. See `sim/engine.py::SimulatorEngine._reset_parts`.

A contact has one too: a DIP or tilt switch burns when it carries more than its rating. Every part that has a rating needs a reading here. If it has none, it can never burn, and the owner asked for damage "on every component".

Pins and chips go by their data sheets:

- **Supply:** a warning above the recommended range and damage above the absolute maximum, `sim/parts/integrated.py::ICModel.burns` and `sim/parts/base.py::PoweredPart.SUPPLY_BURNS`. A 74HC warns above 6 V and breaks above 7 V.
- **Outputs:** `sim/parts/integrated.py::ICModel.most_amps`, 25 mA for a 74HC, 35 mA for its buffers and registers. A board's pin warns above 40 mA and breaks above 80 mA, a micro:bit's at 15 and 30 mA, and all pins of an Uno together at 200 and 400 mA.
- **Signals above the supply:** "Signal too high" for 5 V at a 3.3 V pin or at a chip on 3.3 V, unless the chip is made for it, `sim/parts/integrated.py::ICModel.takes`. An output gives too little current to break the pin at once, so this only warns up to 7 V, while a supply wired straight to the pin breaks it. What comes through a resistor is harmless and says nothing.

## Diagnostics

`sim/diagnostics.py::diagnose` finds what is wrong before Play. It builds the circuit once more beside the engine, gives everything its power, sets the pins of the boards HIGH and LOW in turn, and reads the same limits as `sim/stress.py::stress_readings`. So a new part with a supply range, a rating or conductors is checked without any code there.

- An error burns something or shorts a supply. A warning is a part or a board that will not run.
- It must be silent about a circuit that works. When it cannot tell, because a chip or a contact decides, it says nothing, see `sim/diagnostics.py::_Survey.knows`. A changeover switch or relay leaves one side before it comes to the other, so it may choose between plus and minus, see `sim/diagnostics.py::_Survey.without`.
- Loose inputs are no finding. See `simulator-circuit-rules`.
- A finding names the part as the schematic does, and holds the wires that solve it or the wire that has to go.

## Light

LED brightness is an average over a short window, so PWM looks steady and slow blinking stays sharp. See `sim/light.py::LightOutput`. The part gives a level, and the canvas only draws it.

## Checks

`selftest/test_parts.py` covers all of this without a window, `selftest/test_solver.py` and `selftest/test_accuracy.py` the solver, and `selftest/test_diagnostics.py` the findings. `selftest/test_components.py::test_inputs`, `selftest/test_components.py::test_shorts`, `selftest/test_components.py::test_rgb_mix`, `selftest/test_components.py::test_ac`, `selftest/test_components.py::test_capacitors`, `selftest/test_components.py::test_supply_behind_parts` and `selftest/test_components.py::test_multimeter` hold the circuit rules above. For the rest start with `selftest/test_parts.py::test_board_power`, `selftest/test_parts.py::test_dc_supply_meter`, `selftest/test_parts.py::test_board_load_meter`, `selftest/test_parts.py::test_usb_undervolt`, `selftest/test_parts.py::test_passive_stress`, `selftest/test_parts.py::test_supply_stress` and `selftest/test_parts.py::test_damage_isolation`. Then run `selftest/test_gui.py` and `selftest/test_wiring.py::check_undervolt` for what the person sees.
