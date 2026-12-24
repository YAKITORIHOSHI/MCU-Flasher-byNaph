---
name: simulator-interface
description: The window of MCU Simulator. Covers the layout, MCU, Components and AI tabs, panels, toolbar, status, themes, refresh timers, the engine lock and wording. Read before adding a control, a readout, a timer or anything that reads the engine from the window.
---

# The window

## Layout

- Left: the Circuit and Schematic tabs, both open maps with −, + and Fit. See `simulator-wiring`.
- Right: **MCU**, **Components** and **AI**, and nothing else at the top level. This is an owner's rule.
  - MCU has one tab for each board, and each board has the pages Sketch, Build, Serial, Pins and Inspector. Build is its Build Console.
  - Inspector shows the board first, then a card for each part wired to it. The owner wants part Inspectors here and not in Components.
  - Components has the library and nothing else, at full height.
  - AI has MCU Flasher's assistant. See `simulator-assistant`.
- Toolbar: project, Resources, Play, Pause, Stop, Reset, speed, theme, charge flow, labels, the BETA tag and the status.

| Piece | Code |
| --- | --- |
| Everything joined | `gui/main_window.py::MainWindow._build_ui` |
| Scrolling board tabs | `gui/board_tabs.py::BoardTabs` |
| Board Inspector, and the MCU tab without a board | `gui/inspector.py::BoardPanel`, `gui/inspector.py::NoBoard` |
| Which parts belong to which board | `gui/inspector.py::boards_by_part` |
| Library cards | `gui/component_library.py::ComponentLibrary` |
| Serial, Properties | `gui/panels.py` |
| Part cards in the Inspector | `gui/panels.py::PartsPanel` |
| Pins page | `gui/pins_panel.py::PinsPanel` |
| How each build went, on the map's lower left, and the window after a failed one | `gui/build_status.py::BuildCard`, `gui/build_status.py::BuildNotice` |
| Heat and scorch marks | `gui/damage_art.py::StressMarks` |
| Sketch editor | `gui/code_editor.py::CodeEditor`, with Monaco on top from `gui/code_editor.py::MonacoHost` |
| Sketch words and colors, for both editors | `gui/arduino_syntax.py::WORDS`, `gui/arduino_syntax.py::INKS` |

Clicking a board opens its tab. Clicking a part opens the Inspector of a board it is wired to, scrolls to its card and outlines it. See `gui/main_window.py::MainWindow._inspect`. Dragging or placing something never switches tabs, and neither does pressing a pushbutton while the simulation runs.

A part belongs to every board it reaches through wires, breadboards, resistors or other parts. A shared supply or ground alone only counts when nothing else connects the part. Parts without a board go under their own heading in every Inspector, so no part is ever without a card.

A new feature for one board goes on that board's pages. A new feature for a part goes in its Inspector or Properties. Ask the owner before you add another top tab.

## The engine lock

The engine runs on its own thread.

- Take `sim/engine.py::EngineThread.lock` around every read or change of engine, hub or parts. Without it, the window can see a half finished change.
- Hold it briefly. Never open a dialog, read a file or wait inside it.
- Refresh code asks for the lock with a short timeout and skips one frame if the engine is busy. Keep it that way, or the window stutters.
- Engine events run on the engine's thread. `gui/main_window.py::EngineBridge` carries them to the window through Qt signals. Never touch a widget from an engine callback.
- The window sends input through `sim/engine.py::SimulatorEngine.post`.

## Refresh

- `gui/main_window.py::MainWindow._refresh_frame` draws motion, only while something runs.
- `gui/circuit_canvas.py::CircuitView.paintEvent` draws while it holds the engine lock. Every part and wire that is drawn needs Python's own lock, and with a running engine each of them waits for it: 150 parts took 420 ms a frame that way and take 30 ms now. Keep the drawing inside the lock.
- A circuit that cannot reach real time shares the time out: `gui/main_window.py::MainWindow._refresh_frame` skips frames until drawing took no more than a fifth of it, as `sim/engine.py::EngineThread.behind` and `gui/circuit_canvas.py::CircuitView.frame_seconds` say. A circuit that keeps up draws 60 times a second.
- Qt asks an item for its bounding box many times in every frame. Keep that method cheap, as `gui/canvas_items.py::PartItem._caption_place` does for the names.
- `gui/main_window.py::MainWindow._refresh_live` updates values, and only for the page that is showing.
- Add to these two instead of adding a new timer.

## Readouts stay still

A value that changes must not move or resize anything around it. The owner reported this on the Pins page, and it holds everywhere.

- Use `gui/panels.py::SteadyLabel` for changing text, and fixed columns in tables.
- Change a widget only when its text really changed.
- While the circuit is off, show `gui/panels.py::IDLE` or nothing, not an old value.

## State and status

- `gui/main_window.py::MainWindow._update_controls` decides which buttons work and what the status says. Do not set them elsewhere.
- `gui/build_status.py::STATES` has the words and colors of a build. `gui/main_window.py::_BoardProgram` keeps the state, and `gui/main_window.py::MainWindow._show_builds` brings the card up to date.
- `gui/main_window.py::MainWindow._sync_board_power` is the one place that turns running, USB and supplies into powered boards. It is safe to call again at any time.

## The sketch editor

- `gui/code_editor.py::CodeEditor` is a Qt text field and always holds the sketch. Read and change the text there, as with any other field, and Monaco follows.
- `gui/code_editor.py::MonacoHost` is the one Monaco of a window. It moves to the sketch that is showing, so never make one for each board.
- `gui/code_editor.py::MonacoHost.fit` tells the page its size when it shows or resizes. Monaco measures once and then keeps the old width.
- The last keystrokes reach the text field a moment after they are typed. Call `gui/code_editor.py::CodeEditor.sync` before you save, compile or compare a sketch.
- Monaco itself is `../src/editor/bundle.js` and belongs to MCU Flasher. Change only the simulator's page, `gui/code_editor.html`.
- `main.py` draws web pages without the graphics card, by setting QT_QUICK_BACKEND to `software`. The glass shows through Monaco that way, and it needs no graphics driver. Keep that setting.

## Look

- Colors, glass and fonts come from `gui/theme.py`, which uses MCU Flasher's own theme so that the two apps match. Never write a color for text or a panel by hand.
- `gui/theme.py::sim_icon` is the simulator's own icon, and `gui/theme.py::application` gives its windows their own taskbar button.
- The map and the schematic have a nearly solid background, so that parts and wires stand out.
- Every change must be readable in all of `gui/theme.py::THEMES`.
- Pictures of parts and boards are shown as they are, with no tint for hover or selection.

## Words

Plain, short sentences that say what to do next, such as "Connect 5 V and GND". Name things as the person sees them. No code names, no blame and no jargon where a plain word exists.

## Checks

`selftest/test_gui.py` for the whole window, `selftest/test_editor.py` for the sketch editor, `selftest/test_wiring.py::check_panel_tabs`, `selftest/test_wiring.py::check_power_and_pins` and `selftest/test_wiring.py::check_board_tabs_and_cards` for the panels. `selftest/screenshot.py` makes pictures to look at.
