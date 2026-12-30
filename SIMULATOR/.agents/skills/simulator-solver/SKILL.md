---
name: simulator-solver
description: How MCU Simulator calculates a circuit. Covers the curves of diodes, transistors, op-amps, coils and motors, the solver and its fast build, steps of time, PWM and AC, what meters and the oscilloscope read from it, how it is checked against SPICE, and what is still simplified. Read before touching sim/solver/, sim/circuit.py, sim/transient.py, sim/waves.py, sim/metering.py or the numbers of a part.
---

# How a circuit is calculated

`simulator-electrical` says what the circuit model promises: nets, supplies, damage. This is about how the numbers come about.

The owner wants people without a board to rely on it, see `simulator-circuit-rules`. So a part follows the curve of its datasheet, and nobody rounds a number because it "looks" right. `selftest/test_accuracy.py` compares 71 circuits with ngspice.

## From a part to an equation

1. A part lists its paths in `sim/parts/base.py::Part.conductors`: two pins, ohms, and the volts lost on the way. Where those two numbers don't say it, a law from `sim/solver/laws.py` takes the place of the volts.
2. `sim/pinhub.py::PinHub` joins the paths into groups of nets. A net that a supply, a pin or a ground holds is known, all others are unknown.
3. `sim/solver/core.py::Core` finds the voltages at which Kirchhoff's current law holds in every unknown net. It does so with Newton's method, as SPICE does. `sim/circuit.py::solve` calls it once for a circuit without a store.
4. Each part hears its share in `sim/parts/base.py::Part.on_current`, and meters read the same flows.

The laws:

| Law | For | What it knows |
| --- | --- | --- |
| `sim/solver/laws.py::junction`, `sim/solver/laws.py::diode` | Diodes, LEDs, Zener and TVS | The exponential curve, series resistance, breakdown |
| `sim/solver/laws.py::simple_diode` | A drop that a datasheet only gives in volts | The same curve through that point |
| `sim/solver/laws.py::bipolar` | Transistors | Gain that falls at high current, saturation, Early voltage, breakdown of the base |
| `sim/solver/laws.py::mosfet` | MOSFETs | Threshold, on resistance, conduction below the threshold |
| `sim/solver/laws.py::regulator`, `sim/solver/laws.py::light` | LM317, currents that light or a chip's own need sets | Reference, dropout, limit |
| `sim/solver/laws.py::amplifier` | Op-amps | Gain, bandwidth, slew rate, output resistance, 25 mA limit |
| `sim/solver/laws.py::capacitor`, `sim/solver/laws.py::coil`, `sim/solver/laws.py::motor` | Stores | Charge, current, and for a motor also its speed as the voltage that it makes |

A part with a store keeps its state between two groups: `sim/parts/base.py::Part.charge` gives it and `sim/parts/base.py::Part.keep` takes it. Nets inside a part, as between the resistance and the junction of a chip's output, are in `sim/parts/base.py::Part.INNER`.

**Numbers come from the maker's SPICE model or the typical value of the datasheet**, with the part's name beside them. After a new part, add its circuit to `selftest/spice_circuits.py`.

## Steps of time

- A group without a store is solved once per change. One with a store is a `sim/transient.py::Charging` and runs on by itself.
- Inside the core a step has two parts, and the difference between them says how long the next may be. So the steps are short after a switch and long when little happens. Never put a fixed step in there.
- A pin on PWM, a generator and an AC supply are sources with a period inside the core. It steps exactly onto each edge.
- A cycle that ends where it began repeats itself and is not solved again, `sim/transient.py::STILL_VOLTS`. While only a slow store still moves, the group works out one cycle and leaps over many, `sim/transient.py::Charging._jump`.
- A group that nobody reads may lie behind for `sim/transient.py::MOST_DEFERRED`. A read brings it up to now, so call `sim/transient.py::Charging.look` before you use its voltages.
- An AC supply gives its wave in steps of the hub. Each step tells the core its slope and how long that holds, or the source would run on in a straight line when the next step is late. That once put hundreds of volts on a capacitor behind a rectifier.
- `sim/waves.py::Wave` keeps a whole AC cycle once four were alike, and puts it back. What works out the same paths in between calls `sim/waves.py::Wave.disturb`.
- **What a circuit does must not depend on how often it is looked at.** A slow window looks ten times in a second, a fast one five hundred times. `sim/engine.py::SimulatorEngine.run_idle` cuts the time into looks of a millisecond, and `sim/pinhub.py::PinHub.reach` lets a chip act at the very moment when a voltage gets to its threshold. After each such act it works out the next threshold of every group that the act touched, also of one for which nobody waited before. Without that the second half of a 556 ended its pulse with the next look, and a servo trembled while its knob stood still. `selftest/test_chips.py::test_servo_tester` holds it, and `selftest/test_every_part.py::seen_rarely` runs every kind of part with short and with long looks.
- **What a chip waits for** comes from the chip: `sim/parts/base.py::Part.compares` names the pins that it reads, and `sim/parts/base.py::Part.watches` the thresholds, as a share of another pin's voltage and some volts. The core compares them at the end of each step and finds the moment in between by itself, `sim/transient.py::Charging.expect`. This also holds for a group without a capacitor beside an AC supply or a generator, for a threshold that itself moves, and for the 74HC14 and 74HC132, which oscillate with a resistor and a capacitor.
- **AC supplies and generators go first.** `sim/engine.py::SimulatorEngine._swing` takes their steps in the order of time, and `sim/pinhub.py::Net.since` says when a step began, so whatever switches in the middle of a step sees the voltage of that moment and not the step from its start again.
- Switch every path that turns at the same moment in one go, `sim/pinhub.py::PinHub._answer`. One after the other, a bridge conducts in a state that it never has.
- Whatever `sim/pinhub.py::PinHub._solve` and `sim/pinhub.py::PinHub._work_out` remember is kept by its paths **and the order of its nets**. The same group can be found from another end, and then two nets would swap their voltages.
- `sim/pinhub.py::Branch.lately` averages a pin that switches quickly only while it does. After a few short pulses a meter shows the present.
- While the circuit is off, a pin drives nothing. `sim/pinhub.py::PinHub.outputs_changed` then follows only switched conductors. Otherwise every chip would have its loose pins solved again at Stop, which took 34 s with 48 chips.

## When it finds no answer

- A step of Newton's method is limited at each junction, so a diode cannot leap to a million amperes.
- `sim/solver/core.py::Core._agree` counts a result that is no number as a failure, and `sim/solver/core.py::Core._recover` starts again from a quiet circuit. Keep both: without them one wrong number spread through the whole group and ended the app.
- `sim/engine.py::SimulatorEngine` swallows an error of a part's `tick`, so that one part cannot stop the rest. When a part does nothing, call its `tick` directly and read the error.

## The fast build

`sim/solver/core.py` runs as plain Python, and `build_avr.py` makes C of it with the types in `sim/solver/core.pxd`. It is some fifty times as fast, and setup copies it from `prebuilt/`. Everything in that file works on plain numbers in arrays for this reason.

- After any edit to the two files run `build_avr.py`, or everybody gets the slow one. `selftest/test_bootstrap.py` fails when it was forgotten.
- C has no bounds check. An index out of range ends the app without a message, so try a change with the plain core first.
- `sim/` never imports Qt, and the core knows nothing of parts.

## What meters and the oscilloscope read

- `sim/metering.py::Currents` measures all parts at once from the pieces of time that each group keeps, weighed by their length. It reads whole periods, so a ripple does not make a number jump.
- It is asked ten times in a second. A supply that was turned sets `sim/pinhub.py::PinHub.stale`, and the next look measures anew.
- A meter shows a mean, or RMS as soon as the value goes above and below zero.
- The oscilloscope gets the steps of the core themselves through `sim/pinhub.py::PinHub.traces`, so it shows a spike of a microsecond. It measures against its own GND clip.

## Two supplies, and below ground

Two supplies or batteries in series give plus and minus, as an op-amp needs. `sim/pinhub.py::PinHub._ground_stacks` finds which net is the ground: the one that a board or a generator holds, or else the minus of the lowest supply. That also holds for two supplies with their plus on one net: only the lower minus is the ground, and the other one floats. Volts below ground are negative numbers everywhere, so compare with a minus and never with 0.

## Batteries

`sim/parts/batteries.py::DrainingBattery` takes what it delivers from its ampere hours, and `charged` is the percent that is left. Its own volts follow a curve of its type, and its resistance grows to four times. The circuit is only told when either changes enough to matter, because every change is solved anew. `drain` lets time go 60 or 3600 times as fast for the battery alone, so that a person can watch it. Each battery has its types in `TYPES`, a table of `sim/parts/batteries.py::Cell`, which also says which ones take a charge back. Volts are those that a maker prints, so a full Li-ion one gives 8.4 V and not 7.4. The comment above the tables says which ohms and amperes are estimates. The USB cable is no such battery.

## What is still simplified

Say so when somebody asks how exact it is.

- **Outputs of boards and logic ICs** hold their voltage whatever they give. A real pin has about 25 Ω and a 74HC output about 40 Ω, so an LED at one takes up to a tenth less in reality. Too much current gives a warning and then burns, see `simulator-electrical`.
- **Batteries** start at the volts on their label, although a new alkaline one has 1.6 V. They do not recover while they rest, and temperature and age do not matter.
- **Inputs** have no diode to the supply. A signal above it warns and does not feed the chip backward. An Uno's inputs switch at one voltage, 2.2 V, and have no gap between LOW and HIGH.
- **The TXS0108E** is `sim/parts/integrated.py::TranslatorIC`. Each side is held HIGH through 4 kΩ and LOW through 400 Ω, so a load below 50 kΩ to GND pulls a HIGH down, as the data sheet warns. Its short push at each edge is left out.
- **Chips have no delay.** A comparator, a 555 and a gate answer at once. Nobody adds up the current of all outputs of a chip against the limit of its supply pins.
- **PWM at a comparator's input** counts as two states of the timer, and a filtered one as its average.
- **78xx regulators** lose a fixed voltage at least, and let no ripple through.
- **Stepper coils** are resistances, and **MOSFETs** have no charge in their gate.
- **A bench supply's current limit** does not see the charging of a capacitor, nor a load across two stacked supplies. Behind a coil it counts a switching transistor with its average over a cycle, and a coil on AC with its impedance, `sim/dc_load.py::DCLoad`.
- **A transformer's core** does not saturate, and its losses are only those of its wire.
- **Heat** changes the lamp's filament and the regulators' protection, and no other curve. All junctions are at 27 °C.
- **Exactly equal parts:** two equal LEDs share a current evenly. Real ones never do.
- An oscillator far above a few kilohertz falls behind real time. Nothing in the window says so yet.

## Other engines

`selftest/test_solver.py::check_reference` holds the answers of spice-lite, a SPICE in Python with an MIT licence that the owner pointed to. The owner also named InSpice, which drives ngspice under the GPL, and BetterSPICE, under the AGPL with a Commons Clause. Take ideas from those two and no code: this repository is public and under the MIT licence. ngspice itself only makes the answers of `selftest/spice_circuits.json`, on the computer of whoever changes them.

## Checks

- `selftest/test_accuracy.py` runs everywhere and needs no ngspice. Give it names, such as `steady` or `waves`, to run a part of it. `selftest/test_accuracy.py::test_nothing_runs_away` and `selftest/test_accuracy.py::test_ac_supply_that_is_interrupted` hold the errors above.
- A new circuit goes into `selftest/spice_circuits.py`, once as parts and once as a netlist. Run that file where ngspice is installed, and it writes the answers.
- When a number moves, find out whether ngspice moved too. Never change the tolerance to make a circuit pass.
- `selftest/test_accuracy.py::test_speed` fails when a circuit with a rectifier and a motor on PWM needs more than the time it shows.
