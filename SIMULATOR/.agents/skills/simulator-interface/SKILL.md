---
name: simulator-interface
description: The window of MCU Simulator. Covers the layout, MCU, Components and AI tabs, panels, toolbar, status, themes, refresh timers, the engine lock and wording. Read before adding a control, a readout, a timer or anything that reads the engine from the window.
---

# The window

## Layout

- Left: the views **Circuit**, **Schematic**, **Components** and **Diagnostics**, and **Print** at the end of their row. On a narrow map Print and then the tabs give up what they can spare, see `gui/main_window.py::MainWindow._fit_views`. The first two are open maps with −, + and Fit, and the circuit also has Capture. See `simulator-wiring`.
- Right: **MCU**, **Inspector**, **Components** and **AI**, and nothing else at the top level. This is an owner's rule. The handle between the two sides slides the right one away.
  - MCU has one tab for each board, and each board has the pages Sketch, Build, Serial and Pins. Build is its Build Console.
  - Inspector follows the chosen board. It shows the board first, then a card for each part wired to it, then the wireless parts.
  - Components has the library and nothing else, at full height.
  - AI has MCU Flasher's assistant. See `simulator-assistant`.
- Toolbar: project, Resources, Play, Pause, Stop and Reset on a dark dock, then speed and charge flow, and on the right the sun and moon and the status.

| Piece | Code |
| --- | --- |
| Everything joined | `gui/main_window.py::MainWindow._build_ui` |
| The toolbar with its dock, and the sun and moon | `gui/top_bar.py::TopBar`, `gui/top_bar.py::ThemeToggle` |
| Scrolling board tabs | `gui/board_tabs.py::BoardTabs` |
| Board Inspector, and the MCU tab without a board | `gui/inspector.py::BoardPanel`, `gui/inspector.py::NoBoard` |
| Which parts belong to which board | `gui/inspector.py::boards_by_part` |
| Library cards | `gui/component_library.py::ComponentLibrary` |
| The view Components, what the circuit is made of | `gui/parts_table.py::PartsTable` |
| The view Diagnostics, and the thread that finds the problems | `gui/diagnostics_page.py::DiagnosticsPage`, `gui/diagnostics_page.py::Checker` |
| Print, one PDF in the Exports folder or another one | `gui/printout.py::PrintDialog`, `gui/printout.py::save_pdf` |
| The right side as a drawer, and its handle | `gui/drawer.py::Drawer` |
| The colors for wires | `gui/wire_colors.py::add_menu`, `gui/wire_colors.py::WireColorsDialog` |
| The cards of the router and the phone | `gui/wireless.py::RouterCard`, `gui/wireless.py::PhoneCard` |
| Serial, Properties | `gui/panels.py` |
| Part cards in the Inspector | `gui/panels.py::PartsPanel` |
| The card of the chosen part, on the map | `gui/part_card.py::PartCard` |
| The save every ten seconds, see `simulator-projects` | `gui/autosave.py::AutoSave` |
| The tools that float over the map while a person draws | `gui/drawing_tools.py::DrawingTools` |
| Linked to the Cloud or not, and when it was saved, on the Cloud and Project buttons | `gui/main_window.py::MainWindow._show_place` |
| The text in an empty page, list or map | `gui/panels.py::EmptyNote` |
| The keys of the keyboard that work buttons and switches | `gui/trigger_keys.py::TriggerKeys` |
| Pins page | `gui/pins_panel.py::PinsPanel` |
| How each build went, on the map's lower left, and the window after a failed one | `gui/build_status.py::BuildCard`, `gui/build_status.py::BuildNotice` |
| Heat and scorch marks | `gui/damage_art.py::StressMarks` |
| Sketch editor | `gui/code_editor.py::CodeEditor`, with Monaco on top from `gui/code_editor.py::MonacoHost` |
| Sketch words and colors, for both editors | `gui/arduino_syntax.py::WORDS`, `gui/arduino_syntax.py::INKS` |

Clicking a board opens its tab under MCU, or shows it in the Inspector when that is open. Clicking a part shows its card at the top right of the map, from `gui/main_window.py::MainWindow._selection_changed`, and never opens another tab. An Inspector that is open already scrolls to the part and outlines it. See `gui/main_window.py::MainWindow._inspect`. Dragging or placing something never switches tabs, and neither does pressing a pushbutton while the simulation runs.

A part belongs to every board it reaches through wires, breadboards, resistors or other parts. A shared supply or ground alone only counts when nothing else connects the part. Wireless parts and parts without a board go under headings of their own, so no part is ever without a card.

A new feature for one board goes on that board's pages. A new feature for a part goes in its Inspector or Properties. Ask the owner before you add another top tab.

## The circuit's own process

Python lets only one thread of a program work at a time, so the circuit and the drawing would share one processor core. From Play until Stop the circuit therefore runs in a program of its own, and the window's engine is `sim/own_core.py::OwnCoreEngine`.

- `sim/own_core.py::OwnCoreEngine.set_live` hands the parts, wires, programs and EEPROMs to `sim/circuit_process.py::CircuitProcess.begin` and gets them back at Stop. There every board with a program has a chip again before the wires go off, because a pin that is let go can look like the start of a byte to a serial line. A board keeps an ATtiny's program without the empty end of its memory, so fill it up to `FLASH_BYTES` before you build a chip from it. While `away` is true, the engine, hub and parts in the window are a copy that stands still by itself.
- The window calls `sim/own_core.py::OwnCoreEngine.look` before it draws. Then `sim/mirror.py::show` puts the newest frame of `sim/mirror.py::Watcher` into that copy. A frame has only what changed. The parts bring all their attributes, so a new part needs nothing here, unless it remembers a lot, as an oscilloscope does. Then `sim/parts/base.py::Part.for_window` gives the window what is in its picture. A frame of many kilobytes takes time from the circuit and from the drawing. Something new that the window reads from the engine, the hub or a board needs a line in `sim/mirror.py::Watcher._others` and in `sim/mirror.py::show`.
- A paused circuit can change. `sim/own_core.py::OwnCoreEngine.change_circuit` does that on both sides at once.
- Never write to a part, net or board of the copy: the next frame takes it back, and the circuit never hears of it. Call the engine. A new function of the engine that changes the circuit goes into the lists in `sim/own_core.py::OwnCoreEngine`: `_there` waits and shows at once what it did, `_told` never waits, for a slider or serial text, `_asked` is for the radio's threads.
- What a part remembers must survive a pickle. What it cannot send, or what each side has of its own, is in `sim/mirror.py::LEFT_OUT`.
- The ESP32 emulators and the radio stay with the window. `gui/main_window.py::MainWindow._locked` therefore takes no lock while the circuit is away, and `sim/own_core.py::OwnCoreEngine.sample_esp` answers later.
- An edit of the circuit switches it off first, brings it home and starts it again, as before. The process stays, so a Play takes a few hundredths of a second.
- When the process ends or stays silent for `sim/own_core.py::SILENT` seconds, the circuit comes home as the last frame shows it, switched off, and `gui/main_window.py::MainWindow._circuit_lost` tells the person. The reason goes to `crash.log`.
- Where the process cannot start, or with MCU_SIM_CORE set to `window`, the circuit runs on a thread of the window as the next section says. Both ways must work.

## The engine lock

Without a process of its own the engine runs on a thread of the window.

- Take `sim/engine.py::EngineThread.lock` around every read or change of engine, hub or parts. Without it, the window can see a half finished change.
- Hold it briefly. Never open a dialog, read a file or wait inside it.
- Refresh code asks for the lock with a short timeout and skips one frame if the engine is busy. Keep it that way, or the window stutters.
- Engine events run on the engine's thread. `gui/main_window.py::EngineBridge` carries them to the window through Qt signals. Never touch a widget from an engine callback.
- The window sends input through `sim/engine.py::SimulatorEngine.post`.

## Refresh

- `gui/main_window.py::MainWindow._refresh_frame` draws motion, only while something runs.
- The graphics card draws the map where there is one, and the processor where there is none. Both use the same `paint` of every part, board and wire, so there is one drawing to change. The next two points are about the processor's way.
- `gui/circuit_canvas.py::CircuitView.paintEvent` draws while it holds the engine lock. Every part and wire that is drawn needs Python's own lock, and with a running engine each of them waits for it: 150 parts took 420 ms a frame that way and take 30 ms now. Keep the drawing inside the lock, through `gui/circuit_canvas.py::CircuitView.engine_rests`. It waits a moment for a step of the engine that takes long, and then shows the last picture again, so that the window never stands still.
- `gui/circuit_canvas.py::CircuitView.draw_picture` keeps the map without its charges as one picture and draws only the areas again that Qt reports as changed. The charges move over it, see `gui/circuit_canvas.py::CircuitScene.place_charges`. What Qt does not report stays old on the map, as with an item that ignores the zoom, so call `update` on the scene there. When all of a scene changes, Qt reports only its `sceneRect`, and the map is larger. `gui/circuit_canvas.py::CircuitView._changed` therefore asks for the whole view then, or a new wire far from the middle would show only after the next move. `selftest/test_wiring.py::check_seen_at_once` holds that.
- A drag of the map moves that picture and draws only the strip that comes into view, `gui/circuit_canvas.py::CircuitView._drag_by`. The rest behind a whole pixel is kept for the next move, or the drawings would shift against each other.
- `gui/map_surface.py::MapSurface` draws everything on the map with the graphics card, through Direct3D 11 on Windows and OpenGL on Linux. A part paints itself on `gui/card_painter.py::CardPainter`, which has the calls of a QPainter and writes down shapes: ellipses, rectangles, lines, arcs, lights and pictures. The shaders in `gui/shaders` work out their pixels. A text or an odd outline becomes a picture once, in `gui/card_painter.py::Atlas`.
- A drawing on the card stays until its item calls `update`, or Qt changes its place, its choice or its opacity, see `gui/canvas_items.py::Repainted`. A new kind of item on the map needs that class first in its bases. What lies over the parts comes from `gui/circuit_canvas.py::CircuitScene.paint_marks`, `gui/circuit_canvas.py::CircuitScene.paint_front` and `gui/canvas_items.py::WireItem.paint_contacts`, for both ways.
- Moving or zooming the map paints nothing for the card. After a zoom the texts and the dots of the grid become sharp once it has rested a moment, a few in each frame. Until then the card stretches the ones it has. The charges move on the card from one number, `gui/circuit_canvas.py::CircuitScene.charges_come`; `gui/canvas_items.py::WireItem.flow_on_card` writes them down again only for another sign, value or way. The memory of a display goes to the card as it is, with `gui/card_painter.py::CardPainter.display`.
- What CardPainter does not have makes it draw that whole part as one picture with the processor, each time that it changes. That works but is slow, so `selftest/test_graphics_card.py` fails for it. Give CardPainter the missing call, or draw the part with the ones that it has.
- `gui/map_surface.py::find_card` asks for a card before the window has to do with it, because a window that was once drawn through a software card stays slow. There is no switch for it. `gui/main_window.py::MainWindow._use_graphics_card` writes "starting" into the settings until the first frame is there. After two starts in a row that ended before that, maybe because of a driver, the processor draws for `gui/main_window.py::CARD_RESTS` days. Windows can name a virtual screen as its first card, or the slow one of a laptop's two, so `gui/map_surface.py::_choose_card` picks the one that Windows calls the strongest, `gui/windows_cards.py::strongest`. The editor does not depend on it, because web pages are drawn without the card. About says who draws the map, and why it is not a card. The shaders are built with `pyside6-qsb`, and their first line says how. `MCU_SIM_GPU=any` lets a software card through, for tests.
- A circuit that cannot reach real time shares the time out: `gui/main_window.py::MainWindow._refresh_frame` skips frames until drawing took no more than a fifth of it, as `sim/engine.py::EngineThread.behind` and `gui/circuit_canvas.py::CircuitView.frame_seconds` say. A circuit that keeps up draws 60 times a second.
- Qt asks an item for its bounding box many times in every frame. Keep that method cheap.
- Displays, servos and other moving parts are drawn again in every frame, the rest every 60 ms. `gui/circuit_canvas.py::CircuitScene` keeps the moving ones in `_animated_parts`.
- `gui/main_window.py::MainWindow._refresh_live` updates values, and only for the page that is showing and the card on the map.
- Add to these two instead of adding a new timer.
- A widget that floats measures itself again when its layout asks, as `gui/part_card.py::PartCard.eventFilter` does. A timer comes late while an assistant keeps the window busy. Qt shows new rows later and leaves them out of the size until then.
- `gui/panels.py::PartsPanel.sync` keeps the card of every part that stays, so adding a part costs one card.

## Readouts stay still

A value that changes must not move or resize anything around it. The owner reported this on the Pins page, and it holds everywhere.

- Use `gui/panels.py::SteadyLabel` for changing text, and fixed columns in tables.
- Change a widget only when its text really changed.
- While the circuit is off, show `gui/readouts.py::IDLE` or nothing, not an old value.

## Other threads

Compilers, emulators, the running circuit and the radio have their own processes or threads. `sim/network.py::Loop` is the one thread of the radio. What it needs from the engine goes through `gui/main_window.py::MainWindow._locked`, and what the window shows of it is a finished value that another one replaces, such as `sim/bluetooth.py::PhoneView`.

Python collects its garbage on whichever thread asks for memory at that moment. When a closed window went that way on another thread, Qt crashed. `gui/main_window.py::MainWindow` therefore hands this to MCU Flasher's collector, which works between two events of the window.

## The keyboard

- `gui/trigger_keys.py::TriggerKeys` sees every key before the window's fields do, as an event filter on the window's handle. On the whole application it would run for every event of the program. It takes a key only when a button or switch has it, the circuit is on, and `gui/trigger_keys.py::TriggerKeys._typing` says that nobody types.
- Something new that takes text needs nothing when it is a Qt field or a web page. Anything else that wants letters belongs into that method.
- A key that is down is remembered by its place on the keyboard, because Shift changes its name. Repeats do nothing. When the window loses the keyboard, nobody says that a key comes up, so `gui/trigger_keys.py::TriggerKeys.let_go` lets all buttons up. Call it as well before a circuit stops or goes.
- What a key does goes the way of the mouse, through the same signals and `sim/engine.py::SimulatorEngine.press`, so both look the same.
- F5 to F9 run the circuit: play or pause, pause, stop, reset and charge flow. They, Escape, Tab, Backspace, Delete and everything with Ctrl, Alt or the Windows key stay with the app. An older project can have F6 to F9 on a button (`gui/trigger_keys.py::FORMER`): it opens, and the button has no key. In a run, a key of a button goes before the map's own `+`, `-` and `0`. While stopped, R, M and U have their usual work.

## State and status

- `gui/main_window.py::MainWindow._update_controls` decides which buttons work and what the status says. Do not set them elsewhere.
- `gui/build_status.py::STATES` has the words and colors of a build. `gui/main_window.py::_BoardProgram` keeps the state, and `gui/main_window.py::MainWindow._show_builds` brings the card up to date.
- `gui/main_window.py::MainWindow._sync_board_power` is the one place that turns running, USB and supplies into powered boards. It is safe to call again at any time.

## The sketch editor

- `gui/code_editor.py::CodeEditor` is a Qt text field and always holds the sketch. Read and change the text there, as with any other field, and Monaco follows.
- `gui/code_editor.py::MonacoHost` is the one Monaco of a window. It moves to the sketch that is showing, so never make one for each board.
- An outside change, such as an assistant's, replaces only the characters that differ, so the colors, the cursor and the scroll position stay. `sim.check` in `gui/code_editor.html` puts the colors of the code back when something took them.
- `gui/code_editor.py::MonacoHost.fit` tells the page its size when it shows or resizes. Monaco measures once and then keeps the old width.
- The last keystrokes reach the text field a moment after they are typed. Call `gui/code_editor.py::CodeEditor.sync` before you save, compile or compare a sketch.
- Monaco itself is `../src/editor/bundle.js` and belongs to MCU Flasher. Change only the simulator's page, `gui/code_editor.html`.
- `main.py` draws web pages without the graphics card, by setting QT_QUICK_BACKEND to `software`. The panel shows through Monaco that way, and it needs no graphics driver. Keep that setting.

## Look

- `gui/palette.py` has every color of the light and the dark look, and `gui/theme.py` hands them out by what they are for, such as `gui/theme.py::accent` and `gui/theme.py::map_color`. Never write a color for text or a panel by hand.
- `gui/look.py::stylesheet` styles the controls and comes after MCU Flasher's own stylesheet. `gui/look.py::install` puts our painters and tokens in place of MCU Flasher's glass, in this program alone, so its dialogs match too. It runs when `gui/theme.py` is imported, so import that before any window of `../main/qt`.
- Give a button the property `look`: `key` for the one main action, `quiet` for a dotted outline. Without it, a button is a raised grey key.
- `gui/look.py::paint_well` and `gui/look.py::paint_groove` draw a pressed-in area and an etched line on what we paint ourselves.
- Red, green, orange and the one accent are for states and for small things. Everything else is grey.
- `gui/theme.py::sim_icon` is the simulator's own icon, and `gui/theme.py::application` gives its windows their own taskbar button.
- The map and the schematic have a solid background, so that parts and wires stand out. `gui/canvas_items.py::WireItem` draws an edge around a wire whose color is close to it, such as black on the dark map.
- A PDF goes on white paper: draw what goes there inside `gui/theme.py::on_paper`, with the colors in `gui/look.py`'s PAPER.
- Every change must be readable in all of `gui/theme.py::THEMES`.
- Pictures of parts and boards are shown as they are, with no tint for hover or selection.

## Words

Plain, short sentences that say what to do next, such as "Connect 5 V and GND". Name things as the person sees them. No code names, no blame and no jargon where a plain word exists.

## Checks

`selftest/test_gui.py` for the whole window, `selftest/test_editor.py` for the sketch editor, `selftest/test_wiring.py::check_panel_tabs`, `selftest/test_wiring.py::check_power_and_pins` and `selftest/test_wiring.py::check_board_tabs_and_cards` for the panels. `selftest/screenshot.py` makes pictures to look at.
