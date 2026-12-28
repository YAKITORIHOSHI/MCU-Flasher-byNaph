---
name: simulator-schematic
description: See and arrange the schematic of an MCU Simulator project with the `sim schematic` command. Covers moving, turning, mirroring and aligning symbols, leading wires through chosen corners, removing crossings and overlaps, and rewiring a pin. Use when the person asks for a tidier schematic, or after you built or changed a circuit.
---

# Arranging the schematic

The schematic draws the same circuit as the map, as symbols and nets. You may arrange it freely. The person sees every step on
the **Schematic** tab, it is saved with the project, and `{sim} undo` takes a step back.

## See it

- `{sim} schematic` lists each symbol with its place and pins, each net with the corners of its wires, and at the end what to
  improve: symbols that overlap, wires that run over a symbol or on each other, and every crossing.
- `{sim} screenshot schematic` draws it. Open the picture before you start and when you are done.
- A net for power or ground is drawn in pieces, each with its own ground sign or a tag such as 5V or U3 OUT. Pieces with
  the same tag are one net, so no wire has to join them. `route ID.PIN X,Y` leads a wire there in place of a mark.
- Breadboards and wireless parts are not drawn. Pins that a breadboard joins are in one net.

## Arrange it

| To | Use |
| --- | --- |
| Put the middle of a symbol somewhere | `{sim} schematic move led003 450 200` |
| Turn or flip it | `{sim} schematic turn led003 90`, `{sim} schematic mirror led003` |
| Put symbols in one line | `{sim} schematic align row res001 led003`, or `align column` |
| Lead a pin's wire through corners you choose | `{sim} schematic route led003.K 520,340 200,340` |
| Let the wires of a net find their own way again | `{sim} schematic route led003.K auto` |
| Move the wires of one pin to another | `{sim} schematic rewire mcu.12 mcu.11` |
| Start again from the automatic layout | `{sim} schematic arrange` |

Places are X,Y in the drawing's own numbers. X grows to the right and Y grows down. They are not the places on the map.
A moved symbol goes to the closest grid line, or level with the pin that it is wired to, and its wires follow.
Only `rewire` changes the circuit. It needs a stopped simulation, and the sketch must use the new pin too.

## What reads well

0. The drawing is always wider than tall. This is the owner's rule, so never stack everything in one column. Supplies and
   regulators are left of the board, loads right of it. `{sim} schematic arrange` starts from that.
1. Keep the board where it is, and put each part level with the pin that it uses, so its wire is one straight line.
2. Put parts in series in one row: board, resistor, LED. Signals run from left to right.
3. Turn a part by 90° when one end goes to a supply or to GND.
4. Leave 60 or more between two symbols with their names, and a free lane of 20 beside a pin for its bend.
5. Order the rows as the pins are ordered on the board. That removes most crossings.
6. Move symbols first. Lead a wire by hand only for what is still crossed or crowded after that.

Repeat until `{sim} schematic` says that nothing overlaps or crosses, or only a crossing is left that cannot be avoided. Then look
at the picture. A person's own arrangement stays as it is, unless they asked you to change it.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
