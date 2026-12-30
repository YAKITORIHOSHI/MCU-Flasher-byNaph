---
name: simulator-app-rules
description: The owner's own decisions about MCU Simulator as a program, such as the systems it runs on, its setup, updates, menu entries and speed, and about how to work on it. Read before changing setup, launchers or performance, and before you commit.
---

# What the owner decided about the app itself

This is a part of `simulator-user-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### Every change works on Windows and on Linux

- **Asked:** 2026-12-24, "Consider all OS then push it on github."
- **Where:** `sim/host.py` holds what differs between them.
- **Guard:** `selftest/test_bootstrap.py::test_no_package_is_missed`, and every selftest run on Windows as well.

### Many parts and several boards must not lag

- **Asked:** 2026-12-24, "Please also improve the engine for this so it won't lag that much when using too much components or even multiple boards." On 2026-12-25, about an Uno with an ST7789 display behind a 74HC4050, "Simulator was LAGGING so so much!" The same day, about an ATtiny85 behind an AC supply and a bridge rectifier, "this simple simulation makes my PC lags so much. Please use hardware acceleration, utilize CPU, RAM, and GPU/iGPU." On 2026-12-27, about relays, motors and an AC supply on one board: "The charge and simulator slows down when I drag the simulator map to move the viewing", "When AI was editing the components on the simulator, the whole app lags so much", and "When I let AI takeover for a little while, the whole app was laggy even if AI was not running". On 2026-12-30: "when I try to move a wire or something and AI does not even working at that time and just thinking, it lags so much but I can drag the simulator map just fine."
- **Where:** `sim/spi.py::SpiBus` and `sim/parts/integrated.py::LogicIC.repeats` for a display behind level shifters, `sim/waves.py::Wave` for an AC supply, `gui/circuit_canvas.py::CircuitView.draw_picture`, `gui/map_surface.py::MapSurface`, `gui/main_window.py::MainWindow._refresh_frame`, `sim/pinhub.py::PinHub._solve`, `sim/avr/peripherals.py::AVRTimer._share` and `gui/wire_routes.py::route_wire`. Since 2026-12-27 also `sim/circuit.py::decompose`, `sim/dc_load.py::DCLoad.limit`, `sim/engine.py::CALM_STEP`, `gui/circuit_canvas.py::CircuitView.engine_rests`, `gui/circuit_canvas.py::CircuitView._drag_by` and `gui/assistant.py::AssistantPage.busy_lately`. Since 2026-12-30 also `gui/circuit_canvas.py::CircuitScene._lay_wires` with `gui/wire_routes.py::WirePaths` and `gui/wire_routes.py::Nearby`, and `gui/panels.py::PartsPanel.sync`.
- **Guard:** `selftest/test_components.py::test_shifted_display`, `selftest/test_components.py::test_repeated_wave`, `selftest/test_wiring.py::check_drawing_and_engine_take_turns`, `selftest/test_wiring.py::check_kept_picture`, `selftest/test_graphics_card.py::main`, `selftest/test_parts.py::test_solutions_are_kept`, `selftest/test_cpu.py::test_timer0_reads`, `selftest/test_solver.py::check_limits`, `selftest/test_wiring.py::check_dragged_map`, `selftest/test_wiring.py::check_moving_in_a_large_circuit` and `selftest/test_wiring.py::check_cards_that_stay`.
- **Ours:** an assistant makes large circuits, so what a move or an edit costs must not grow with the whole circuit. A circuit that is too large for real time runs in slow motion and gets four fifths of the time. Drawing gets the rest, so the map stays usable. The graphics card draws the map where there is a real one, as the next rule says. The emulated chips stay on the processor: one instruction depends on the one before, which a graphics card cannot speed up.

### The running circuit has a processor core of its own

- **Asked:** 2026-12-29, "Yes, add it", to giving the circuit and the chips of the boards a process of their own, because they shared one program and mostly one core with the drawing.
- **Where:** `sim/own_core.py::OwnCoreEngine`, `sim/circuit_process.py::CircuitProcess` and `sim/mirror.py::Watcher`.
- **Guard:** `selftest/test_own_core.py`, `selftest/test_wiring.py::check_circuit_lost`, and every other window test, which runs that way too.
- **Ours:** nobody has to choose anything, and it looks and works as before. Buttons react at once. When that process ends or hangs, the simulation stops, the circuit and the sketches stay as they are, and a notice says so. The process never outlives the window. Where it cannot start, the circuit runs in the window's program.

### The graphics card draws, and the processor works out the circuit

- **Asked:** 2026-12-29, "Remove the GPU checkbox on top, and just enable it by default because I want you to focus the iGPU/GPU on the visuals itself and let alone CPU process the flow simulation, as for GPU it can be used on the TFT or OLED display and even the charge flow animation, make it work or make a function where the whole simulation visuals runs on the iGPU/GPU." The same day: "make it hardware accelerated and even set the settings on max performance. The util of GPU when simulator was running were only at 9%, why?"
- **Where:** `gui/map_surface.py::MapSurface`, `gui/card_painter.py::CardPainter`, `gui/windows_cards.py::strongest`, `gui/shaders/`, `gui/canvas_items.py::WireItem.flow_on_card` and `gui/main_window.py::MainWindow._use_graphics_card`.
- **Guard:** `selftest/test_graphics_card.py`, which compares both ways for every kind of part, the displays, the charges, light and dark.
- **Ours:** it looks the same as before on both ways. Without a real graphics card, or when it fails, the processor draws the map by itself, and About says why. The Schematic tab and Print stay on the processor, because nothing moves there. A low load on the card is right: the map is little work for it, and what takes time is the circuit, which only the processor can work out. So the way to more pictures is that the circuit keeps the window waiting less: it has a process of its own. Of two cards the strongest draws. The app changes no settings of Windows or of the card's driver.

### The simulator works on Windows and Linux with AMD64, and refuses ARM

- **Asked:** 2026-12-23, "Make sure that this will work on Windows 10/11 AMD(restrict for ARM), Ubuntu LTS AMD(restrict for ARM), Mint Linux, and Fedora."
- **Where:** `bootstrap.py::admit`, `launcher/`, `windows_compile.py` and `sim/host.py`. `sim/engine.py::EngineThread` keeps the window usable on Windows.
- **Guard:** `selftest/test_bootstrap.py::test_admission`, every selftest run on Windows as well, and `selftest/test_parts.py::test_engine_leaves_room_for_the_window`.
- **Ours:** the ESP32 emulators and the fast processors of the Uno and the micro:bit are ready-made in `prebuilt`, so that nobody needs a compiler for them.

### An executable starts it, and its own setup misses nothing

- **Asked:** 2026-12-23, "Create an executable for Simulator too", and "CRITICAL: Add a dedicated bootstrap for this since the dependencies of this simulator project was a different kind so please make sure that this simulators' bootstrap won't miss a thing." Also "It also re-downloads the Arduino-CLI instead of using the existing one installed by MCU Flasher", and "MUST ONLY USE THE EMBEDDED PYTHON AND NOT THE PYTHON DOWNLOADED ON USERS PC".
- **Where:** `bootstrap.py`, `bootstrap_window.py` and `launcher/`.
- **Guard:** `selftest/test_bootstrap.py`, and a start on a system with nothing installed.
- **Ours:** the large ESP32 compiler is offered and not forced. Nothing that setup downloads depends on the computer's clock being right.

### Setup installs updates by itself

- **Asked:** 2026-12-23, "Make sure to full that Bootstrap of Simulator auto downloads the new updates just like the rest does."
- **Where:** `bootstrap.py::update_application`, with MCU Flasher's own updater.
- **Guard:** `selftest/test_bootstrap.py::test_updates` and `selftest/test_bootstrap.py::test_update_restart`.

### Every program puts a missing one back

- **Asked:** 2026-12-23, "Simulator Bootstrap - on the background, check for MAIN and LITE mode existence and when one of them were missing then fix it via re-downloading them. This also goes for both MAIN and LITE, they should check for others then re-download then is missing."
- **Where:** `bootstrap.py::check_folder` and `bootstrap.py::restore_programs`, with MCU Flasher's `../src/modules/app_update.py::restore_missing_programs`. `launcher/windows.cs` and Lite's `../LITE-MODE/src/restore.rs` bring MCU Flasher back when no Python is left to run.
- **Guard:** `selftest/test_bootstrap.py::test_restored_folder`, and `../direct/verify_app_update.py`.
- **Ours:** only absent files are added, at most three downloads a day, and never in a Git checkout or with updates turned off.

### The setup window has its own design

- **Asked:** 2026-12-23, "Redesign bootstrap for simulator, don't make it the same as the MAIN. If you look on both main and lite bootstrap, they have different bootstrap designs so it should apply to Simulator too."
- **Where:** `bootstrap_window.py::Board` and `bootstrap_window.py::SetupWindow`. `launcher/windows.cs` draws the small window before it in the same colors.
- **Guard:** `selftest/test_bootstrap.py::test_window`.
- **Ours:** the circuit board, its colors from the simulator's icon, and a light and a dark version that follow the saved theme.

### The window and its dialogs have the app's own title bar

- **Asked:** 2026-12-27, with a picture of a Windows title bar, "Time to get rid of this, make the MCU Flasher MAIN/LITE and Simulator windows undecorated and make it app design aligned one for it respectively."
- **Where:** `gui/main_window.py::MainWindow`, `gui/panels.py::PropertyDialog` and `gui/theme.py::application`, with MCU Flasher's `../main/qt/window_frame.py`.
- **Guard:** `selftest/test_wiring.py::check_title_bar` and MCU Flasher's `../direct/verify_window_frame.py`.
- **Also:** 2026-12-30, with a picture of the small icon in the title bar above the logo in the toolbar: "redundant image for all APPS(MAIN, LITE, and SIMULATOR) - preserve the original app icon respectively." So `TitleBar(self, icon=False)` for a window with a logo in its toolbar. MCU Lite has one row and always had one logo. Dialogs keep the icon in their bar, because it is their only one, and the taskbar shows it as before.
- **Ours:** dragging the bar moves the window, a double click maximizes it and its edges resize it. A new window or dialog takes its bar from there; the system's file choosers stay as they are.

### An empty place says that it is empty

- **Asked:** 2026-12-30, with pictures of the empty Inspector and an empty box in the Cloud window: "At least put something on an empty container something telling 'Nothing's here' or something."
- **Where:** `gui/panels.py::EmptyNote`, for the map, the schematic, the Inspector and a search in the library. MCU Flasher's `../main/qt/cloud_sketch_panel.py::CloudSketchPanel` writes the one in the Cloud window.
- **Guard:** `selftest/test_wiring.py::check_empty_places` and `selftest/test_projects.py::check_cloud_button`.
- **Ours:** it also says what puts something there, and goes while a person places or draws the first thing: `gui/main_window.py::MainWindow._show_empty_map`. A new page or list gets such a text from the start.

### Setup windows have round corners and no title bar

- **Asked:** 2026-12-23, "Make the Bootstrap Windows for All Simulator, LITE, and MAIN no window decoration - meaning there will be no close button or minimize, make it smooth and decent to look at. Make it a circular edge."
- **Where:** `bootstrap_window.py::SetupWindow` with `../main/qt/frameless.py`, and `launcher/windows.cs`.
- **Guard:** `selftest/test_bootstrap.py::test_window`.
- **Ours:** any empty part drags the window. After a failure it shows **Close**, so nobody is stuck with it.

### Every setup lists all three programs in the menus

- **Asked:** 2026-12-23, "they will add all executable for each on shortcut so it can be searchable on windows search".
- **Where:** `bootstrap.py::add_menu_entries`.
- **Guard:** `selftest/test_bootstrap.py::test_menu_entries`.

### Hovering shows nothing that is already on the screen

- **Asked:** 2026-12-23, "remove the floating card/panel when the mouse hovered on something obvious".
- **Where:** `gui/canvas_items.py` and `gui/component_library.py`. Pins, wires and icons without a caption keep theirs.
- **Guard:** `selftest/test_gui.py::main`.

### AI skills describe the whole app and stay current

- **Asked:** 2026-12-22, "Add skills for all AI to use, all-out the inclusion of how this app should work it should be future proof."
- **Where:** `AGENTS.md`, `.agents/skills/` and `selftest/test_skills.py`.
- **Guard:** `selftest/test_skills.py::main`.

### Stay in this folder, and commit only when asked

- **Asked:** 2026-12-22, "Work with SIMULATOR folder and focus on that." The folder has been part of the public repository since 2026-12-23: "Include it on the push and on the project as a whole."
- **Where:** `simulator-start-here`, under Work safely.
- **Guard:** No test yet, because this is about how to work and not about the code.
