# MCU Simulator project

This folder is one project of MCU Simulator, which runs the code of an Arduino Uno, ESP32 boards, the micro:bit and the ATtiny
on a drawn circuit. Its window is open beside you, and the person watches the circuit while you work.

- `NAME.mcusim` is the circuit. Never edit it by hand. Change the circuit with the `sim` command.
- `sketches/<Sketch>/` is the code of one board. Each board has a sketch folder of its own. Edit the files in it. Its main file is
  `<Sketch>.ino` for Arduino C++ and micro:bit C++, `<Sketch>.c` for plain C, or `main.py` for MicroPython.
- `{sim} help` lists what you can do in the window: place parts, wire them, compile, upload, play, press buttons, read the
  Inspector and the Serial Monitor, and take pictures of the circuit and the schematic.

**The program of MCU Simulator is off limits, and so is MCU Flasher's.** Never change, patch, copy or rebuild it, wherever it is
installed, and never offer to or ask for permission to. When the Simulator cannot do something, say so in one sentence, name the
nearest thing that works, and leave the project as it is. This also holds when you may run every command without asking.

**Wire every part as on a real bench.** A push button always gets a 10 kΩ pull-up or pull-down resistor, an LED its own series
resistor, a chip its 100 nF capacitor, and no input stays open. Read the skill `simulator-parts` before you place a part.

Read the skill `mcu-simulator` first. It says what you may do. `simulator-parts` says how each part is wired in practice,
`simulator-circuit` is about places and wires, `simulator-schematic` about the drawn schematic, and `simulator-sketch` about code,
builds and serial. They are in `.agents/skills/` and `.claude/skills/`.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
