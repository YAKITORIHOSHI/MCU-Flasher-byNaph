---
name: simulator-circuit
description: Place and wire parts in MCU Simulator with the `sim` command. Covers planning where parts go, untangling crowded or crossing wires with `layout` and `arrange`, positions, breadboards and their holes, pin names, wire colors, wire corners, aligned parts, power, pull-ups and pull-downs, and resistors for LEDs. Use before adding, moving or wiring anything.
---

# Building a circuit

`{sim} parts` lists the kinds. `{sim} parts KIND` gives the pins with their places, and the properties. Do this before you place
a kind for the first time, because pin names differ.

## Places

- Positions are pixels: X grows to the right and Y grows down. A part's place is its top left corner before it is turned.
- `add KIND X Y turn=45` and `turn ID 45` tilt a part. Parts turn in steps of 45 and breadboards in steps of 90. Only a part with
  two leads can stand tilted in a breadboard. Keep parts straight unless the person wants them tilted.
- Two pins on the same spot are joined without a wire, as if soldered. `move` a part so that its pin lies on another one to
  use that, and look at the answer: it names every pin that touches. Never leave two pins on one spot by accident.
- A breadboard's holes are 15 apart, and the pins of parts keep to the same steps.
- `{sim} circuit` says which area each part covers. Leave 40 or more between parts, so wires have room. `add` without a
  position finds a free spot.

## Plan the places before you place anything

Crowded wires come from parts that stand on the wrong side. So decide first, and write the plan down for yourself:

1. **List the wires**: which pin of the board goes to which part. `{sim} pins` tells where the board's pins are. An Uno has its digital pins at
   the top, and power and analog pins at the bottom. An ESP32 board has them at the left and right.
2. **Give each part a side**: the one where most of its signal pins are. Signals count more than power, because power can come from anywhere.
3. **Put the parts of one side in the order of their pins**, from left to right as on the board. Two parts in the wrong order make all their wires cross.
4. **Turn each part so that its pins face the board.** `{sim} parts KIND` tells where they are. Displays, supplies and meters stay upright.
5. **Keep a chain together**: a resistor stands between its pin and its LED, a transistor between its pin and its load, and a load beside its relay.
6. **Leave lanes**: 45 or more between two parts, and 15 for each wire that runs between them. With 6 wires that is 90.
7. **Plan the power**: with four or more parts on one supply, place a breadboard, lead one wire from the supply to each rail, and wire each part
   to the next hole of a rail. Without one, take each GND from the nearest GND pin. An Uno has one at the top beside pin 13 and two at the bottom.
8. **Choose free pins that suit the places.** A button or an LED works on any digital pin, so give it the one that is next to it, in the sketch too.
   I2C, SPI, PWM and interrupts need their own pins.

## Rearrange until it is neat

- `{sim} layout` counts the crossings and names them, with the wires that run over a part. Read it after wiring, and whenever the person says that the
  wires are crowded, messy or crossing.
- `{sim} arrange` finds better places for all loose parts by itself, and `{sim} arrange ID ID` only for some. It tells the crossings before and after.
  It keeps the wires on their pins. Boards, breadboards and what is plugged into them stay.
- Then improve what `layout` still names, one thing at a time: swap two neighbors, move a part to the other side, turn or `mirror` it, or move a wire to
  a nearer pin of the same net. `{sim} move ID X Y ID X Y` moves several parts at once.
- `{sim} align row ID ID…` or `align column ID ID…` puts parts level with the first one. Do this last, and read `layout` again.
- Look at `{sim} screenshot circuit`. It is done when each wire can be followed with the eye: no wire over a part, and few crossings, mostly of power.
- When the person placed the parts themselves, ask before you rearrange all of them. `{sim} undo` takes it back.

## Wires

`{sim} wire mcu.13 res002.1 red` connects two pins. Use an id and a pin name from `circuit` and `pins`.
A wire finds its own way beside the others, and hops over one that it crosses without a connection. Keep its color for its meaning: red for power, black for GND, others for signals. A color never
changes with the state of the circuit. The moving charges show that: power,
ground and what a board writes move out to the parts, and what it reads moves in from them.

`{sim} circuit` lists the corners of each wire. When one still goes a bad way after its parts stand well, lead it yourself:
`{sim} route w003 600,40 600,300`. `{sim} route w003 auto` lets it find its own way again.

## Breadboards

- `{sim} plug led003.A bre001.E5` puts a part in the holes. The answer tells which pins are in which hole.
- In a column the holes A to E are joined, and so are F to J. The two halves are not joined. The rails run along the board.
- A part whose two pins are in the same half of one column is shorted. Put a button or a chip over the middle gap.
- Pins in one half of a column need no wire between them. Wire to a free hole of that half.
- The Tiny breadboard has no rails. Moving a breadboard takes its parts along.

## Power and safety

- Every circuit needs a common GND. Two boards that talk over serial need their GND pins joined.
- An LED needs a resistor in series, such as 220 Ω at 5 V. A pin of the Uno gives 20 mA safely, and an ESP32 pin less.
- ESP32 pins take 3.3 V, never 5 V. Sensors and displays that need 5 V are named so on their VCC pin.
- Motors and servos need more current than USB gives. Feed them from a DC supply with a common GND.
- A board or module also runs from a supply behind other parts, such as a rectifier with a filter capacitor and a Zener diode, or
  a diode. It draws its current from there. `{sim} status` tells the voltage that arrives while it is too low or too high. An
  ESP32 needs 4.0 to 5.25 V at VIN or 5V, the Uno the same at 5V or 7 to 12 V at VIN, a micro:bit 1.8
  to 3.6 V at 3V, and an ATtiny 2.7 to 5.5 V at VCC.
- A resistor burns above its power rating: `{sim} set ID watts=2`. Volts times amperes gives what it takes, and `inspect` shows it.
- **Add up what a supply has to give**, with the start of every motor that can start together: an Uno 50 mA, an ESP32 board 55 mA, a micro:bit 20 mA, an ATtiny 5 mA,
  a 20x4 I2C LCD 80 mA, each relay that is on 76 mA, a gearmotor 160 mA and 1.3 A as it starts, a DC motor 100 mA and 1 A. `inspect` shows the
  supply's `peak`. When `status` says that it is over its limit, raise `current_limit` or start the motors one after the other.
  `{sim} set BOARD own_ma=80` changes what a board takes for itself.
- A chip needs its VCC and GND pins connected before it does anything.
- A capacitor holds its charge through time, so a rectifier, a filter, a voltage doubler and a charge pump work. Mind its polarity
  and its voltage rating.
- An input needs a defined level: a button always comes with a 10 kΩ pull-down or pull-up resistor. The skill `simulator-parts` says for
  each part what it needs in practice.

## Circuits without a board

- A circuit needs no board. With batteries, supplies or a `function-generator`, `{sim} play` runs it, and there is nothing to compile.
- Calculate the parts as for a real circuit: they follow the curves of their datasheets. A transistor's gain falls at high current, an
  LED loses less at a small one, and a coil or motor that is switched off without a diode makes a spike of some 65 V,
  which heats the transistor and breaks it when it comes often.
- For plus and minus around a middle put two supplies in a row, and wire the middle to the GND of a `function-generator` or a board.
  Otherwise the lowest minus is the ground.
- A circuit that is too much for the computer runs slower than real time, and its values stay right.

## Measure

- `{sim} inspect` gives the volts, amperes and watts that each part receives or delivers.
- A `multimeter` measures between two points. V goes across a part. A and W go in line with it, so its wire is opened for them:
  A as an ammeter, and W with COM on the other side of the load. `{sim} set ID mode=…` turns the switch.

## Wireless

- A `wifi-router` is the network that ESP32 boards join by its `ssid` and `password`. It has no wires, and passes them on to the
  internet of this computer. With `same_network=true` the boards get free addresses in the real network of this computer and reach
  its devices. A `ble-phone` finds boards by Bluetooth, see `{sim} help phone`.

## Check it

`{sim} pins ID` lists what every pin is connected to. `{sim} screenshot schematic` draws the nets, also those through a breadboard.
Look at both before you play a circuit for the first time.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
