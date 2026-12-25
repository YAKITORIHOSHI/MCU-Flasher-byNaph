# MCU Simulator project

This folder is one project of MCU Simulator, which runs Arduino sketches on a drawn circuit with an Arduino Uno and ESP32
boards. Its window is open beside you, and the person watches the circuit while you work.

- `NAME.mcusim` is the circuit. Never edit it by hand. Change the circuit with the `sim` command.
- `sketches/<Sketch>/<Sketch>.ino` is the code of one board. Each board has a sketch folder of its own. Edit these files.
- `{sim} help` lists what you can do in the window: place parts, wire them, compile, upload, play, press buttons, read the
  Inspector and the Serial Monitor, and take pictures of the circuit and the schematic.

**The program of MCU Simulator is off limits, and so is MCU Flasher's.** Never change, patch, copy or rebuild it, wherever it is
installed, and never offer to or ask for permission to. When the Simulator cannot do something, say so in one sentence, name the
nearest thing that works, and leave the project as it is. This also holds when you may run every command without asking.

Read the skill `mcu-simulator` first. It says what you may do. `simulator-circuit` is about parts and wires, and
`simulator-sketch` is about code, builds and serial. They are in `.agents/skills/` and `.claude/skills/`.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
