# MCU Simulator: start here

This folder is MCU Simulator, a PySide6 desktop app that runs the code of an Arduino Uno, ESP32 boards, the micro:bit and the ATtiny on a drawn circuit, in Arduino C++, plain C, MicroPython and native micro:bit C++. It has its own skills, which say how the app must behave and where that lives in the code. They are plain Markdown, so any AI tool can read them, with or without skill support.

## Before you change anything

1. Read `.agents/skills/simulator-start-here/SKILL.md`. It has the map of the code, how to run the app and how to work safely.
2. Read `.agents/skills/simulator-user-rules/SKILL.md`, `.agents/skills/simulator-window-rules/SKILL.md` for the window, `.agents/skills/simulator-map-rules/SKILL.md` for anything drawn on the map, `.agents/skills/simulator-wire-rules/SKILL.md` for wires and the schematic, `.agents/skills/simulator-circuit-rules/SKILL.md` for current and power, `.agents/skills/simulator-part-rules/SKILL.md` for parts, `.agents/skills/simulator-look-rules/SKILL.md` for how they look, `.agents/skills/simulator-device-rules/SKILL.md` for displays and the radio, and `.agents/skills/simulator-app-rules/SKILL.md` for setup, systems and speed. These are the owner's own decisions. Keep every one of them unless the owner asks for something else.
3. Read the skill for the area you touch, from the list below.

## The skills

| Read this | When the work is about |
| --- | --- |
| `.agents/skills/simulator-start-here/SKILL.md` | Anything. The map, running the app, safe working |
| `.agents/skills/simulator-user-rules/SKILL.md` | Building, running and projects. What the owner asked for and which test holds it |
| `.agents/skills/simulator-window-rules/SKILL.md` | The same for the window: tabs, Inspector, serial, editor, AI tab, Print and look |
| `.agents/skills/simulator-map-rules/SKILL.md` | The same for the map and boards |
| `.agents/skills/simulator-wire-rules/SKILL.md` | The same for wires, joints and the schematic |
| `.agents/skills/simulator-circuit-rules/SKILL.md` | The same for current, power and damage |
| `.agents/skills/simulator-part-rules/SKILL.md` | The same for the parts themselves |
| `.agents/skills/simulator-look-rules/SKILL.md` | The same for how parts look: pictures, names, legs, black ICs |
| `.agents/skills/simulator-device-rules/SKILL.md` | The same for displays, WiFi and Bluetooth |
| `.agents/skills/simulator-app-rules/SKILL.md` | The same for setup, updates, systems, speed and how to work on the app |
| `.agents/skills/simulator-electrical/SKILL.md` | Nets, supplies, USB power and undervolt, current, overload, damage, warnings |
| `.agents/skills/simulator-solver/SKILL.md` | How a circuit is calculated: curves, steps of time, meters, the check against SPICE, what is simplified |
| `.agents/skills/simulator-boards/SKILL.md` | Boards, pin headers, board drawings, USB plugs |
| `.agents/skills/simulator-components/SKILL.md` | Parts such as LEDs, servos, sensors, displays, ICs and the bench supplies |
| `.agents/skills/simulator-wiring/SKILL.md` | The circuit canvas, wires, breadboards and the Schematic tab |
| `.agents/skills/simulator-sketches/SKILL.md` | Sketches, compiling, Play, uploads, the Uno and micro:bit processors, the ESP32 emulator, serial |
| `.agents/skills/simulator-languages/SKILL.md` | Arduino C++, plain C, native micro:bit C++ and MicroPython: which board takes what, and how each is built |
| `.agents/skills/simulator-projects/SKILL.md` | Saved projects, the file format, opening older files, undo |
| `.agents/skills/simulator-interface/SKILL.md` | The window, tabs, panels, themes, timers, threads |
| `.agents/skills/simulator-assistant/SKILL.md` | The AI tab, the `sim` command, and the instructions that assistants get |
| `.agents/skills/simulator-platforms/SKILL.md` | Windows, Linux, launchers, runtimes, setup, prebuilt tools, settings |
| `.agents/skills/simulator-testing/SKILL.md` | Which selftest to run and how |
| `.agents/skills/simulator-add-board/SKILL.md` | Adding a board, step by step |
| `.agents/skills/simulator-add-component/SKILL.md` | Adding a part, step by step |
| `.agents/skills/simulator-add-behavior/SKILL.md` | Changing or adding a behavior, step by step |

## Always

- Change the skill in the same change as the behavior it describes. Then run `selftest/test_skills.py` with any Python 3.10 or newer. It fails when a skill names something that no longer exists.
- When the owner decides something new, add it to the rule skill for its area with their own words, the code and the test.
- Where a skill and the code disagree, the owner's rule wins over the code, and the code wins over any other description. Say which one was wrong and fix it.
- Work inside this folder. The rest of the checkout is MCU Flasher, a separate app that shares some code with this one.
- Commit or push only when the owner asks. This folder is part of a public repository.
