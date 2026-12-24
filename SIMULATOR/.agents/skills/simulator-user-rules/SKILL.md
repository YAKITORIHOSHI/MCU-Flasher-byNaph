---
name: simulator-user-rules
description: The owner's own decisions about how MCU Simulator must behave, each with their words, the code and the test that holds it. Read before any change a person can see, and add new decisions here.
---

# What the owner decided

These rules came from the owner. Keep each one through any rewrite, also when the code around it changes completely. Only the owner can change a rule, and the newest word wins.

Each rule has the same lines:

- **Asked:** the owner's words and the day.
- **Where:** the code that does it today.
- **Guard:** the test that fails when it breaks.
- **Ours:** a detail we chose, not the owner. It may change if there is a good reason.

To add a rule, copy that shape. `selftest/test_skills.py` checks the Asked, Where and Guard lines.

The rules about the map, the schematic, parts, power and damage have their own skill, `simulator-circuit-rules`.

## Play, compile and upload

### Play starts fast, and Compile & Upload loads the simulated board

- **Asked:** 2026-12-22, "It takes a while before the simulator starts when I hit play", and "compile and run should now compile and upload to the simulator MCU".
- **Where:** `gui/build_cache.py::Firmware` returns an unchanged build at once, `gui/main_window.py::MainWindow._request_run` builds only what changed, and `gui/main_window.py::MainWindow._upload` loads one board.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_builds.py::check_stored_builds`.
- **Ours:** an upload restarts only that board, waits for Play when the simulation is stopped, and a failed build leaves the old program running.

### Secret Keys work in the simulator

- **Asked:** 2026-12-23, "Oh I almost forgot, the secret keys should be accessible to SIMULATOR too." Later that day, about its button: "THE SECRET KEY BUTTON WAS HUGE! FIX IT."
- **Where:** `gui/main_window.py::MainWindow._open_secret_keys` opens MCU Flasher's own window, and `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` gives the keys to a build. `gui/uno_sketch.py::SketchFiles` has the button, a key no larger than the file tab.
- **Guard:** `selftest/test_builds.py::check_secret_key_builds` and `selftest/test_uno_sketch.py::check_secret_keys`.

## The window

### Three tabs hold everything: MCU, Components and AI

- **Asked:** 2026-12-22, a top tab MCU with a row of board tabs, where each board has its own sketch, serial and so on, and a tab Components: "This will hold and contain all components". On 2026-12-24: "Copy the AI on MCU Flasher MAIN and add it on together with Components and MCU TABS."
- **Where:** `gui/main_window.py::MainWindow._build_ui`, `gui/board_tabs.py::BoardTabs`, `gui/component_library.py::ComponentLibrary` and `gui/assistant.py::AssistantPage`.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** clicking a part or a board on the canvas switches tabs, and dragging one does not.

### The Inspector lives in the MCU tab, not in Components

- **Asked:** 2026-12-22, about the part Inspector under the library: "Why does the inspector on Components TAB? Please move it on the MCU tab."
- **Where:** `gui/main_window.py::MainWindow._sync_inspector` fills each board's Inspector, `gui/inspector.py::boards_by_part` decides which parts belong to a board, and `gui/main_window.py::MainWindow._inspect` opens the right one after a click.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** a part wired to several boards is listed under each. Parts without a board have their own heading in every Inspector, and without any board the MCU tab lists all parts below Add a board.

### The AI controls the whole simulator

- **Asked:** 2026-12-24, "This AI must be able to edit codes just like on the MAIN and can do wiring and even place components - more on to that, it should have full access on compile and upload on simulator to monitor if the provided code by them were working as intended, it can read the inspector and serial monitor and even screenshot the whole simulator map and schematic as well. Lastly, add the skills needed so that AI will be aware on what are their permission and control across the project."
- **Where:** `gui/assistant.py::AssistantPage` shows MCU Flasher's own assistant panel, `gui/assistant_commands.py::Commands` does what it asks for, and `assistant/AGENTS.md` with the skills beside it says what it may do. See `simulator-assistant`.
- **Guard:** `selftest/test_assistant.py::check_session` and `selftest/test_assistant.py::check_instructions`.
- **Ours:** it asks through a program named `sim` and works in a saved project only. It cannot open, rename or delete a project.

### The Serial Monitor has a baud rate

- **Asked:** 2026-12-24, "Add Baud Rate for Serial Monitor, I just test RX/TX(UART Communication) just now and it did not work propery", with a picture of an Uno and an ESP32-DevKitC V4 wired TX to RX.
- **Where:** `gui/panels.py::SerialPanel`, `sim/uart.py::received` and `gui/main_window.py::MainWindow._update_uart_links`.
- **Guard:** `selftest/test_wiring.py::check_serial_lines`, `selftest/test_parts.py::test_serial_rates` and `selftest/test_esp32.py::check_linked_sketches`.
- **Ours:** the rates are MCU Flasher's. The monitor follows `Serial.begin()` until the person picks a rate. A wrong rate gives unreadable text, as on a bench, and a line above the text says why two boards do not understand each other.

### Every RX and TX works on every board

- **Asked:** 2026-12-24, "ALL RX/TX(E.g. RX0/TX0 & RX1/TX1) of all MCU must work as intended so have it checked."
- **Where:** `gui/main_window.py::MainWindow._update_uart_links`, `sim/uart.py::EspUarts.ports`, `sim/uart.py::LineSender`, `sim/uart.py::LineReader` and `esp32-gpio.patch`.
- **Guard:** `selftest/test_parts.py::test_uart_pins`, `selftest/test_parts.py::test_software_serial`, `selftest/test_wiring.py::check_serial_lines` and `selftest/test_esp32.py::check_linked_sketches`.
- **Ours:** each hardware port works on its usual pins and on the pins that a sketch chooses, towards another board, another port or its own RX. On the Uno, SoftwareSerial counts as a port up to 57600 baud, because the Uno has only one of its own.

### The sketch editor is Monaco, with the habits of a real code editor

- **Asked:** 2026-12-22, "could you please make the editor monaco too? This code editor was not actually an code editor textfield so better use one so it will be comfortable to use." With "common feature like the auto tab enter when enter hit for new line or auto close parenthesis or brackets". On 2026-12-23, with a picture of a line highlight that stopped halfway and a typewriter font: "Another issue have been found."
- **Where:** `gui/code_editor.py::MonacoHost` shows it over `gui/code_editor.py::CodeEditor` and keeps it as wide as the page, and `gui/code_editor.html` sets it up and names the font.
- **Guard:** `selftest/test_editor.py::check_monaco` and `selftest/test_editor.py::check_text_field`.
- **Ours:** it uses the offline Monaco that comes with MCU Flasher. All boards share one, and each keeps its own undo steps, cursor and scroll position. It suggests Arduino functions while typing. Where Qt WebEngine is missing, the plain text field stays and has the same automatic indents and closing brackets.

### The Sketch page opens all files of the project, like MCU Flasher

- **Asked:** 2026-12-23, "Rework the Sketch TAB, do it just like how does MAIN have it - support the variety of files of the ff.: .c, .cpp, .h, .hpp, .ino, .md(with preview mode too), .txt, .html, .js, and .css". And "Just like the MCU Flasher MAIN, add a divider for WEB Bundles."
- **Where:** `gui/sketch_project.py::belongs` lists them, and `gui/uno_sketch.py::SketchFiles` shows the tabs, with the Web Bundle after a divider.
- **Guard:** `selftest/test_projects.py::check_tabs`.
- **Ours:** new files go into the same folders as in MCU Flasher, and a deleted file is kept in the project's bak folder.

### Resources shows installed libraries and the library index, and no boards

- **Asked:** 2026-12-23, "Add the 'RESOURCES' button on simulator so that users can download libraries from there - REMAKE IT AND IT SHOULD ONLY SHOW INSTALLED LIBRARIES AND LIBRARIES INDEX ONLY AND NOT THE BOARD".
- **Where:** `gui/resources.py::Resources`.
- **Guard:** `selftest/test_projects.py::check_resources`.

### The simulator has its own icon and a BETA tag

- **Asked:** 2026-12-23, "Add a BETA TAG, since this will now be included for public use", and with a picture of three icons, "This is the dedicated MCU Flasher Simulator ICON please use it for windows amd linux".
- **Where:** `gui/theme.py::sim_icon` and `gui/theme.py::application`. `bootstrap.py::add_menu_entries` and the executables use the same icon.
- **Guard:** `selftest/test_projects.py::check_picker` for the tag. Look at the taskbar for the icon.

### The board tabs scroll and have room

- **Asked:** 2026-12-22, "Redo this TABS for Boards, make it scrollable and add a little space".
- **Where:** `gui/board_tabs.py::BoardTabs`.
- **Guard:** `selftest/test_wiring.py::check_board_tabs_and_cards`.

### A selected card shows the real picture

- **Asked:** 2026-12-22, "Remove this selected highlight and just keep showing the real image".
- **Where:** `gui/component_library.py::_thumbnail` gives Qt the same picture for a selected card, so it adds no tint.
- **Guard:** `selftest/test_wiring.py::check_board_tabs_and_cards`.

### The cards fill the Components panel

- **Asked:** 2026-12-22, "How do we handle this certain graphics issue for components section?" We read this as the empty strip beside the cards.
- **Where:** `gui/component_library.py::ComponentLibrary._fit_cards`.
- **Guard:** `selftest/test_wiring.py::check_board_tabs_and_cards`.

### The Pins page is steady and easy to read

- **Asked:** 2026-12-22, "the Pins tab" was "consistently resizing due to consistent changing value of pwm", and "Even that table was hard to understand".
- **Where:** `gui/pins_panel.py::PinsPanel` keeps fixed rows and columns, and `gui/pins_panel.py::pin_reading` puts a pin into words.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.
- **Ours:** used pins come first with the part they are wired to, PWM shows a bar, and unused pins are dimmed. Every changing readout in the app follows the same rule and must not move the things around it.

## Projects

### A simulator project is a folder of its own, with a sketch project for each board

- **Asked:** 2026-12-24, "Per board sketch should have a different sketch project folder on the simulator", "this Simulator Project folder is now separated from the actual sketch project, and to add them or use them on a simulator - they need to include them on the actual project folder dedicated for Simulator to use, you decide how the directory work inside the simulator project folder". This replaces the rule of 2026-12-23 that a circuit lives beside the sketch of MCU Flasher.
- **Where:** `gui/sketch_project.py::ProjectFolder` and `gui/sketch_project.py::BoardSketch`. `gui/board_sketches.py::fill_menu` lets a person choose the sketch of a board.
- **Guard:** `selftest/test_projects.py::check_board_folders`, `selftest/test_projects.py::check_original_sketch` and `selftest/test_projects.py::check_old_files`.
- **Ours:** the layout is in `simulator-projects`. Including a sketch copies it, so the original never changes. No two boards share a folder. Circuits from before still open, and saving them makes a project.

### The project window is MCU Flasher's

- **Asked:** 2026-12-23, "Just like on MCU Flasher MAIN, copy how does Open Project window work and do that too", "Accept it just like how the MCU Flasher MAIN accepts it", and "Rework the 'Open Project' of Simulator and make it exactly how the MAIN Open Projects work."
- **Where:** `gui/projects.py::ProjectPicker`.
- **Guard:** `selftest/test_projects.py::check_picker` and `selftest/test_projects.py::check_cloud_picker`.

### The simulator and MCU Flasher work together

- **Asked:** 2026-12-23, "I want you to synchronize the MCU Flasher MAIN to MCU Flasher SIMULATOR. So the idea is when user was working on both simulator and flasher, the user may working on simulator to test the circuits and components and then flash it using the MAIN Flasher, so as much as possible we want them to work together on stable situation and functionality." Later that day: "Remove Flash Button from the Simulator, let the user open it from their end."
- **Where:** `../main/core/simulator_link.py` holds what both apps share. Here it is `gui/main_window.py::MainWindow._check_folder` and `gui/sketch_project.py::SketchFolder.merge`.
- **Guard:** `selftest/test_projects.py::check_flasher_link`, `selftest/test_projects.py::check_original_sketch`, and MCU Flasher's `../direct/verify_simulator_link.py`.
- **Ours:** the **Simulate** button in MCU Flasher saves first, then shows the simulator's open window or starts it. The project gets a copy of the sketch, and the copy follows when MCU Flasher saves newer code. Play saves the code of every board, so MCU Flasher can open a board's folder and flash what was tested.

### Only Standard Arduino C++, for now

- **Asked:** 2026-12-23, "For the meantime, this SIMULATOR project must only accepts Standard Arduino C++ as the project it can work on and not any other platforms."
- **Where:** `gui/projects.py::ProjectPicker` and `gui/sketch_project.py::SketchFolder.open`.
- **Guard:** `selftest/test_projects.py::check_picker`.

## Working on the app

### Every change works on Windows and on Linux

- **Asked:** 2026-12-24, "Consider all OS then push it on github."
- **Where:** `sim/host.py` holds what differs between them.
- **Guard:** `selftest/test_bootstrap.py::test_no_package_is_missed`, and every selftest run on Windows as well.

### Many parts and several boards must not lag

- **Asked:** 2026-12-24, "Please also improve the engine for this so it won't lag that much when using too much components or even multiple boards."
- **Where:** `gui/circuit_canvas.py::CircuitView.paintEvent`, `gui/main_window.py::MainWindow._refresh_frame`, `sim/pinhub.py::PinHub._solve`, `sim/avr/peripherals.py::AVRTimer._share` and `gui/wire_routes.py::route_wire`.
- **Guard:** `selftest/test_wiring.py::check_drawing_and_engine_take_turns`, `selftest/test_parts.py::test_solutions_are_kept` and `selftest/test_cpu.py::test_timer0_reads`.
- **Ours:** a circuit that is too large for real time runs in slow motion and gets four fifths of the time. Drawing gets the rest, so the map stays usable.

### The simulator works on Windows and Linux with AMD64, and refuses ARM

- **Asked:** 2026-12-23, "Make sure that this will work on Windows 10/11 AMD(restrict for ARM), Ubuntu LTS AMD(restrict for ARM), Mint Linux, and Fedora."
- **Where:** `bootstrap.py::admit`, `launcher/`, `windows_compile.py` and `sim/host.py`. `sim/engine.py::EngineThread` keeps the window usable on Windows.
- **Guard:** `selftest/test_bootstrap.py::test_admission`, every selftest run on Windows as well, and `selftest/test_parts.py::test_engine_leaves_room_for_the_window`.
- **Ours:** the ESP32 emulators and the fast Uno processor are ready-made in `prebuilt`, so that nobody needs a compiler for them.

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

## Ideas the owner dropped

Do not bring these back unless the owner asks.

- Tabs for each MCU inside the Sketch tab. Called off on 2026-12-22 and replaced by the board tabs under MCU.
