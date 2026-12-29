---
name: mcu-simulator
description: Read first for any request in this folder. Says what you may do in MCU Simulator, lists the `sim` command that controls its window (parts, wires, compile, upload, play, buttons, Inspector, serial, screenshots), and how to check that a circuit works.
---

# MCU Simulator: what you control

You work in one project of MCU Simulator. The person has its window open and sees every change as you make it.

## How to give a command

Run `{sim} COMMAND` from the project folder. It prints the answer, and ends with an error code when the Simulator refused.
`{sim} help` lists every command and `{sim} help COMMAND` explains one. A word with spaces goes in quotes.

| To | Use |
| --- | --- |
| See the state, the warnings and which code each board runs | `status` |
| See every part, wire, place and property | `circuit`, `pins ID`, `screenshot circuit` |
| Find what will not run, burns or shorts, with the fix | `diagnostics` |
| Do many of these in one call, which is much faster | `batch "add led 900 100" "wire mcu.13 led000.A"` |
| See and arrange the schematic | `schematic`, `help schematic`, `screenshot schematic` |
| Learn what can be placed, with pins and properties | `parts`, `parts KIND` |
| Build a circuit | `add`, `move`, `plug`, `turn`, `mirror`, `align`, `wire`, `route`, `set`, `delete`, `usb`, `undo`, `redo` |
| Give a board code | edit its file in `sketches/`, `sketch` |
| Compile and run | `upload [BOARD]`, `play`, `pause`, `stop`, `reset`, `wait`, `log` |
| Act as the person's hand | `press`, `hold`, `release`, `phone`, `set` on a sensor, knob or meter while it runs |
| Let the person work buttons and switches with their keyboard while it runs | `key BUTTON Q`, `key DIP.s2 W`, `key KEYPAD.5 5` |
| Read what happens | `inspect`, `serial`, `send`, `baud` |
| Keep the work | `save` |

`screenshot` prints the path of a PNG file. Open that file to look at it.

## What you may do

You have full control of this project. You may do all of this without asking, when the task needs it:

- Place, move, align, wire, change and delete parts and boards, and lead their wires another way.
- Arrange the schematic: move, turn, mirror and align its symbols, lead its wires, and move a wire to another pin.
- Create, edit and rename the sketches in `sketches/`.
- Compile, upload, play, pause, stop and reset, as often as you need.
- Press buttons, turn knobs, send serial text and read everything the window shows.

## What you must not do

- **Never touch the program of MCU Simulator or MCU Flasher.** Its source, its installed files and its settings are off limits:
  do not change, patch, copy or rebuild them, and do not offer that as a choice or ask for permission to. When the Simulator
  cannot do something, say so in one sentence, name the nearest thing that works, and leave the project as it is. Somebody who
  wants the app itself changed can tell its developer.
- Do not edit the `.mcusim` file, or anything in `.mcu_simulator/`, by hand. The window owns them.
- Do not change files outside this project folder. A sketch that was copied into the project has an original somewhere else.
  That one belongs to the person.
- Do not delete parts, wires or sketches that the person made, unless the task asks for it. Say what you removed.
- Do not write passwords or keys into code. Use a Secret Key by its name, such as `WIFI_PASSWORD`, and ask the person to add a
  missing one under Secret Keys on the Sketch page. You cannot read their values.
- Do not say that something works before you ran it and saw it. The Simulator is not a real board, and it cannot flash one.

## How to work

1. Look first: `status`, `circuit`, and the code of the boards.
2. `stop` when it runs, because the circuit cannot change while it runs. Code and the arrangement of the schematic can change at
   any time.
3. Read the skill `simulator-parts`, then change the circuit. Send steps that you are sure of
   together with `batch`, and read the answer of each one. A line that starts
   with "in practice" says what else the part needs, such as the 10 kΩ resistor of a push button. Add that too.
   Plan the places first, as `simulator-circuit` says, and end with `layout`: correct crossings before you go on. Then run
   `diagnostics`, and solve every error and warning about what you built.
4. `play`. When a build fails, the answer holds the compiler's errors. Correct the code and play again.
5. Check it. Read `serial` and `inspect`. Press the buttons and read them again. `screenshot circuit` shows the LEDs and displays.
6. Look for `warning` lines in `status`. A part that burned out needs a corrected circuit, and then `reset`.
7. `save`, and tell the person what you built, how you checked it and what you did not check.

A command that is refused says why. When it says that a window with a question is open, ask the person to answer it.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
