---
name: simulator-assistant
description: The AI tab of MCU Simulator. Covers MCU Flasher's assistant panel in the window, the sim command that lets an assistant wire, compile, run, read and photograph the circuit, its permissions, and the skills that a project gives it. Read before changing the AI tab, a command or those skills.
---

# The AI tab

The person picks one of MCU Flasher's assistants, and it works in the open project: it edits the sketches as files, and does everything else in the window with a small program named `sim`. The person sees each step happen on the circuit.

These skills are for whoever changes the app. The assistant in the tab gets its own, from `mcu_simulator/assistant/skills`.

## The pieces

- `gui/assistant.py::AssistantPage` is the tab. It shows MCU Flasher's own panel, `../main/qt/posix_ai_panel.py` on Linux and `../main/qt/ai_panel.py` on Windows, or says what is missing. An assistant works in a folder, so a Ghost Sketch gets one in the app's cache, `gui/sketch_project.py::GhostFolder`, until the person saves it.
- On Windows the terminal is a program of its own, MCU Flasher's `../src/modules/dedicated_AI.py`. The panel writes this window's colors, surfaces and position into that program's private folder at every change, and the page follows. So both looks work without anything of ours. What an assistant printed for the other look is drawn in the right tint by `../src/editor/terminal_links.js`, which also decides how fast it draws: WebGL with a graphics card, the browser's own text without one. MCU Flasher's skill `mcu-flash-gui-dev` says how OpenCode starts quickly and why its picture holds.
- The drawer can hide the tab while an assistant works. The session goes on, and `gui/drawer.py::Drawer` keeps the panel's width, so its text is not laid out again. `gui/assistant.py::AssistantPage.release_input` gives the keyboard back first.
- `gui/assistant.py::prepare` puts `.mcu_simulator` with the `sim` program into the project, the skills into `.agents` and `.claude`, and an `AGENTS.md` if the person has none of their own.
- `assistant/sim.py` runs outside the window, with nothing but Python's own library. It leaves the words as a file in `inbox` and waits for a file in `outbox`.
- `gui/assistant.py::Channel` reads the inbox and answers. Files are used because assistants run commands in a sandbox that blocks sockets, and files work the same on Windows, on Linux and in network folders.
- `gui/assistant_commands.py::Commands` has one method for each command, named `do_` and the command. Its first line of text is what `sim help` shows.

## What must stay true

- **The same way as a person.** A command calls the function that the button or the mouse calls, so undo, saving, locks and limits hold. Editing needs a stopped simulation here too.
- **Files first.** Before each command the window saves what is typed in it and takes what the assistant wrote. So a build always has the newest code, and a collision asks the person.
- **Never freeze the window.** A command that waits is a generator, and `gui/assistant.py::Channel` goes on with it between two frames. It ends within `gui/assistant_commands.py::LONGEST` seconds, before the assistant's own limit.
- **The person's hand goes first.** While a mouse button is down, `gui/assistant.py::Channel` keeps the commands waiting, for `gui/assistant.py::HAND_FIRST` seconds at most. A command in between would end the drag of a wire and make any other one jerk. `selftest/test_wiring.py::check_hand_before_assistant` holds that.
- **Quick, also a hundred times in a row.** A command lays the wires once, at its end, and the schematic is drawn after the last of several, `gui/assistant.py::AssistantPage.busy_lately`. `gui/assistant_commands.py::Commands.do_batch` does many in one call, because starting `sim` takes longer than most commands.
- **A clear answer.** What cannot be done raises `gui/assistant_commands.py::Refused` with a sentence that says what to do instead. `sim` then ends with an error code.
- **Inside the project.** Words come from an assistant, so check every id, pin, name and number. Nothing here opens, renames or deletes a project, or reads a file outside the project, except to copy in a sketch. Secret Key values are never shown.
- **Arduino C++ first, and the person's language stays.** `gui/assistant_commands.py::Commands.do_sketch` starts a sketch in the language of the board's last one, unless the assistant names another with a word of `gui/languages.py::BY_WORD`. A new board has Arduino C++. `assistant/skills/simulator-sketch/SKILL.md` tells the assistant to use that for general help, and C or MicroPython where the person asks for it or has it already.
- **Practice travels with the part.** `mcu_simulator/assistant/skills/simulator-parts/SKILL.md` has one entry for each kind, and `gui/assistant_commands.py::_in_practice` prints it when an assistant looks at a part or places the first one. An entry starts with the kinds in backticks and a colon, so keep that form.
- **Never the app itself.** An assistant in the tab works on the person's project and leaves the program of MCU Simulator and MCU Flasher alone. Keep that rule in `mcu_simulator/assistant/AGENTS.md` and in the skill `mcu-simulator`.
- **On Windows** the panel needs MCU Flasher's own Python folder. `gui/assistant.py::unavailable` finds it or tells the person to open MCU Flasher once.
- MCU Flasher writes its own instructions into sketch folders. `../main/core/simulator_link.py` names the folder that tells it to leave a simulator project alone.

## The schematic

`gui/assistant_commands.py::Commands.do_schematic` makes its own `gui/schematic_view.py::CircuitSchematic` from the saved arrangement, changes it with the same methods as the mouse, and hands it to `gui/main_window.py::MainWindow._schematic_arranged`. So it works on whichever tab the person has open, and undo and saving hold. Its answer lists what overlaps or crosses, which is how an assistant knows that it is done.

## A new command

1. Add a method `do_name` to `gui/assistant_commands.py::Commands`, with its usage in the first line and one sentence below it.
2. Tell assistants when to use it, in the skill that fits in `mcu_simulator/assistant/skills`. Permissions belong in `mcu-simulator`.
3. Extend `selftest/test_assistant.py::check_session`, which sends real commands from another program.

A feature that a person gets in the window should get a command too, if an assistant would need it.

## Checks

`selftest/test_assistant.py::check_session` for the commands, `selftest/test_assistant.py::check_instructions` for the files in a project, `selftest/test_assistant.py::check_windows_terminal` for the look of the terminal on Windows, and `selftest/test_assistant.py::check_no_window` for an answer when no window is open.
