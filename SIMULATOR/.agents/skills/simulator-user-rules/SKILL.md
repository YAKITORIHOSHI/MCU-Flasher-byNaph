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

## Power and damage

### Too much voltage breaks the part and the simulation goes on

- **Asked:** 2026-12-22, overvoltage must not stop the simulation. The Uno's IC breaks instead, and "Do it on every component".
- **Where:** `sim/power.py::BoardPower` keeps an overdriven board running, `sim/engine.py::SimulatorEngine.advance_stress` breaks it after a while, and `sim/engine.py::SimulatorEngine.run_idle` keeps the rest moving.
- **Guard:** `selftest/test_parts.py::test_damage_isolation`, `selftest/test_parts.py::test_supply_stress` and `selftest/test_gui.py::main`.
- **Ours:** the time until a part breaks, shorter for a bigger overload.

### Show a warning only while a part burns, and no label on a broken part

- **Asked:** 2026-12-22, "don't put the label on the overloaded/damage components just add warning if the component was burning before it actually breaks".
- **Where:** `gui/circuit_canvas.py::CircuitScene.refresh_stress` shows the badge, and `gui/damage_art.py::StressMarks` draws the heat and then the scorch marks.
- **Guard:** `selftest/test_gui.py::main`.
- **Ours:** the toolbar counts burned out parts, and hovering the badge gives the measured value.

### A broken part stays broken until the simulation is reset

- **Asked:** 2026-12-22, "Damaged components must not be recovered just by lowering down the voltage", "it must need a reset simulation".
- **Where:** only `sim/engine.py::SimulatorEngine._reset_parts` repairs a part or a board.
- **Guard:** `selftest/test_parts.py::test_damage_isolation` and `selftest/test_gui.py::main`.
- **Ours:** Stop also repairs, because it ends the simulation. The Uno's own red button does not.

### Reset brings a broken board back with the code it had

- **Asked:** 2026-12-23, "Components was not working as intended if the MCU broke, reset should fix it but it requires me to re-compile and it should not have done that, keep the code working until changed".
- **Where:** `gui/main_window.py::MainWindow._reset`. Only `gui/main_window.py::MainWindow._request_run` compiles, and only a sketch that changed.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_gui.py::main`.

### Nothing lights, moves or shows a value until Play

- **Asked:** 2026-12-22, "DON'T START COMPONENTS OR DISPLAY ANYTHING IF THE SIMULATION WAS NOT YET RUNNING. E.g. DC PSU and LED".
- **Where:** `gui/main_window.py::MainWindow._circuit_on` decides, `sim/engine.py::SimulatorEngine.set_live` switches the circuit, and a part asks `sim/parts/base.py::Part.live`.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.
- **Ours:** Pause keeps the picture as it is, and the supply's knobs can be set while stopped.

### Boards have a red power light, and TX and RX lights that work

- **Asked:** 2026-12-23, L in "RED", "power color red indicator for ESP32 too". With two LEDs, one "should blink fast with inconsistent time interval". With three, "Red is the power, the Green is the Write/Transfer(TX), and the Blue is the Read/Receive(RX)".
- **Where:** `gui/canvas_items.py::BOARD_LAMPS` and `sim/light.py::DataLight`.
- **Guard:** `selftest/test_lamps.py::main`.
- **Ours:** the Uno's TX and RX stay amber. See `simulator-boards`.

### USB gives the Uno 0.5 A and ESP32 boards 2 A, and overloading it makes parts run badly

- **Asked:** 2026-12-22, "the USB power together with each MCU should only 5v@2A", with the real current of LEDs and servos looked up, and later that day "Use 0.5 A on the Uno". When USB is overloaded, "the servo won't run properly due to lack of power" or the LED is "too dim or fluctuating", and the person is led to an external supply.
- **Where:** `sim/power.py::usb_amps`, `sim/usb_rail.py::UsbRail`, `sim/parts/sensors.py::_ServoMotor.load_amps` and `sim/usb_rail.py::UsbRail.alert`.
- **Guard:** `selftest/test_parts.py::test_usb_undervolt` and `selftest/test_wiring.py::check_undervolt`.
- **Ours:** undervolt damages nothing, an Uno carries one servo's start without a warning, its fuse opens after a lasting overload, boards restart when the voltage gets too low, and the warning stands above the board, in the toolbar and in the board's Inspector.

### One scroll step on the DC supply is exactly 0.1

- **Asked:** 2026-12-22, "Scroll Mouse on DC PSU should only increment/decrement exactly +0.1/-0.1".
- **Where:** `gui/canvas_items.py::DCSupplyItem.scroll_setting` and `gui/canvas_items.py::DCSupplyItem.SCROLL_STEP`.
- **Guard:** `selftest/test_wiring.py::check_supply_controls`.

### Each part works the way the real one does

- **Asked:** 2026-12-23, "Make each component work as intended one-by-one."
- **Where:** `sim/parts/`, one class for each part.
- **Guard:** `selftest/test_components.py::main`, where a real Uno program drives each of them.

## Play, compile and upload

### Play starts fast, and Compile & Upload loads the simulated board

- **Asked:** 2026-12-22, "It takes a while before the simulator starts when I hit play", and "compile and run should now compile and upload to the simulator MCU".
- **Where:** `gui/build_cache.py::Firmware` returns an unchanged build at once, `gui/main_window.py::MainWindow._request_run` builds only what changed, and `gui/main_window.py::MainWindow._upload` loads one board.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_builds.py::check_stored_builds`.
- **Ours:** an upload restarts only that board, waits for Play when the simulation is stopped, and a failed build leaves the old program running.

## The window

### Two tabs hold everything, MCU and Components

- **Asked:** 2026-12-22, a top tab MCU with a row of board tabs, where each board has its own sketch, serial and so on, and a tab Components: "This will hold and contain all components".
- **Where:** `gui/main_window.py::MainWindow._build_ui`, `gui/board_tabs.py::BoardTabs` and `gui/component_library.py::ComponentLibrary`.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** clicking a part or a board on the canvas switches tabs, and dragging one does not.

### The Inspector lives in the MCU tab, not in Components

- **Asked:** 2026-12-22, about the part Inspector under the library: "Why does the inspector on Components TAB? Please move it on the MCU tab."
- **Where:** `gui/main_window.py::MainWindow._sync_inspector` fills each board's Inspector, `gui/inspector.py::boards_by_part` decides which parts belong to a board, and `gui/main_window.py::MainWindow._inspect` opens the right one after a click.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** a part wired to several boards is listed under each. Parts without a board have their own heading in every Inspector, and without any board the MCU tab lists all parts below Add a board.

### The sketch editor is Monaco, with the habits of a real code editor

- **Asked:** 2026-12-22, "could you please make the editor monaco too? This code editor was not actually an code editor textfield so better use one so it will be comfortable to use." With "common feature like the auto tab enter when enter hit for new line or auto close parenthesis or brackets".
- **Where:** `gui/code_editor.py::MonacoHost` shows it over `gui/code_editor.py::CodeEditor`, and `gui/code_editor.html` sets it up.
- **Guard:** `selftest/test_editor.py::check_monaco` and `selftest/test_editor.py::check_text_field`.
- **Ours:** it uses the offline Monaco that comes with MCU Flasher. All boards share one, and each keeps its own undo steps, cursor and scroll position. It suggests Arduino functions while typing. Where Qt WebEngine is missing, the plain text field stays and has the same automatic indents and closing brackets.

### The Sketch page opens all files of the project, like MCU Flasher

- **Asked:** 2026-12-23, "Rework the Sketch TAB, do it just like how does MAIN have it - support the variety of files of the ff.: .c, .cpp, .h, .hpp, .ino, .md(with preview mode too), .txt, .html, .js, and .css".
- **Where:** `gui/sketch_project.py::belongs` lists them, and `gui/uno_sketch.py` shows the tabs.
- **Guard:** `selftest/test_projects.py::check_tabs`.
- **Ours:** new files go into the same folders as in MCU Flasher, and a deleted file is kept in the project's bak folder.

### Resources shows installed libraries and the library index, and no boards

- **Asked:** 2026-12-23, "Add the 'RESOURCES' button on simulator so that users can download libraries from there - REMAKE IT AND IT SHOULD ONLY SHOW INSTALLED LIBRARIES AND LIBRARIES INDEX ONLY AND NOT THE BOARD".
- **Where:** `gui/resources.py::Resources`.
- **Guard:** `selftest/test_projects.py::check_resources`.

### The simulator has its own icon and a BETA tag

- **Asked:** 2026-12-23, "Add a BETA TAG, since this will now be included for public use", and with a picture of three icons, "This is the dedicated MCU Flasher Simulator ICON please use it for windows amd linux".
- **Where:** `gui/theme.py::sim_icon` and `gui/theme.py::application`. `bootstrap.py::add_menu_entry` and the executables use the same icon.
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

## Boards and schematic

### The circuit area is an open map without scrollbars

- **Asked:** 2026-12-22, "Remove the scrollbar on the simulator container, make it like an open MAP or Free Map or whatever you call it."
- **Where:** `gui/circuit_canvas.py::CircuitView`, with `gui/circuit_canvas.py::CircuitView.frame_board` behind Fit, and `gui/schematic_editor.py::SchematicViewport` for the same moves in the Schematic tab.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** zoom goes toward the pointer. Fit and the zoom buttons sit in the corner, and a project opens with its whole circuit in view.

### The left button selects, and the middle or right button moves the map

- **Asked:** 2026-12-23, "Mouse was on 'Hand' mode always, it should only do that if user moves/drags the sketch map via click only holding middle mouse button or holding right click on an empty area since hold left click was use for multiple selector."
- **Where:** `gui/circuit_canvas.py::CircuitView.mousePressEvent`.
- **Guard:** `selftest/test_wiring.py::check_open_map`.
- **Ours:** a right click without a drag still opens the menu.

### The map has a solid background

- **Asked:** 2026-12-23, "Increase opacity of the simulator background/map into more less transparent and more on solid background."
- **Where:** `gui/circuit_canvas.py::CircuitView.drawBackground`.
- **Guard:** No test yet, because it is about looks. Compare a picture from `selftest/screenshot.py`.

### A circuit can hold several boards of the same kind

- **Asked:** 2026-12-23, "Multiple MCU with the same board should be doable, like for example two UNO R3's."
- **Where:** `gui/circuit_canvas.py::CircuitScene.can_add_board` and `sim/engine.py::SimulatorEngine`.
- **Guard:** `selftest/test_components.py::test_two_unos`.
- **Ours:** eight boards at most.

### USB is plugged in and out on the board itself

- **Asked:** 2026-12-23, "Remove the 'USB Power' on sketch and just make the USB on each MCU interactable."
- **Where:** `gui/canvas_items.py::BoardItem.usb_hit_rect` and `gui/main_window.py::MainWindow._toggle_usb`.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.

### Wires end on the pin holes of every board

- **Asked:** 2026-12-22, "CRITICAL: Please work on the BOARDS svg's, UNO were perfectly fine but other boards were not".
- **Where:** `gui/canvas_items.py::BoardItem._load_esp_pads` puts terminals on the holes that the drawing marks. The Uno's drawing stays as it is.
- **Guard:** `selftest/test_wiring.py::check_board_artwork` and `selftest/test_uno_sketch.py::check_board_art`.

### The schematic can be rearranged and rewired, and nothing in it can be deleted

- **Asked:** 2026-12-22, drag wires and components and rotate them, "Without them deleting the component or wire, only movable and rewiring".
- **Where:** `gui/schematic_editor.py::SchematicViewport`, `gui/schematic_view.py::CircuitSchematic` and `gui/main_window.py::MainWindow._rewire_schematic`.
- **Guard:** `selftest/test_wiring.py::check_schematic_editing`.
- **Ours:** rewiring needs a stopped simulation, moving does not. Undo works, and the arrangement is saved with the project.

## Projects

### The simulator works in the sketch folder of MCU Flasher

- **Asked:** 2026-12-23, "The SIMULATOR can work on an existing sketch project and just add/generate '.mcusim' file with the same name of the main sketch(E.g. OTA_TEST.ino -> OTA_TEST.mcusim)", and "if the Sketch Project contains '.mcusim' file then please include it on cloud upload."
- **Where:** `gui/projects.py::open_project` and `gui/sketch_project.py::SketchFolder.circuit`. The cloud upload is in `../main/core/cloud_sketch_service.py`.
- **Guard:** `selftest/test_projects.py::check_folder`, and MCU Flasher's own cloud test.

### The project window is MCU Flasher's

- **Asked:** 2026-12-23, "Just like on MCU Flasher MAIN, copy how does Open Project window work and do that too", and "Accept it just like how the MCU Flasher MAIN accepts it."
- **Where:** `gui/projects.py::ProjectPicker`.
- **Guard:** `selftest/test_projects.py::check_picker`.

### The simulator and MCU Flasher work on one sketch together

- **Asked:** 2026-12-23, "I want you to synchronize the MCU Flasher MAIN to MCU Flasher SIMULATOR. So the idea is when user was working on both simulator and flasher, the user may working on simulator to test the circuits and components and then flash it using the MAIN Flasher, so as much as possible we want them to work together on stable situation and functionality."
- **Where:** `../main/core/simulator_link.py` holds what both apps share. Here it is `gui/main_window.py::MainWindow._flash`, `gui/main_window.py::MainWindow._use_folder` and `gui/sketch_project.py::SketchFolder.merge`.
- **Guard:** `selftest/test_projects.py::check_flasher_link`, and MCU Flasher's `../direct/verify_simulator_link.py`.
- **Ours:** the **Flash** button here and the **Simulate** button there. Each saves first, then shows the other app's open window or starts it. Play saves the code too, so what was tested is what gets flashed. Upload stays a click in MCU Flasher.

### Only Standard Arduino C++, for now

- **Asked:** 2026-12-23, "For the meantime, this SIMULATOR project must only accepts Standard Arduino C++ as the project it can work on and not any other platforms."
- **Where:** `gui/projects.py::ProjectPicker` and `gui/sketch_project.py::SketchFolder.open`.
- **Guard:** `selftest/test_projects.py::check_picker`.

## Working on the app

### The simulator works on Windows and Linux with AMD64, and refuses ARM

- **Asked:** 2026-12-23, "Make sure that this will work on Windows 10/11 AMD(restrict for ARM), Ubuntu LTS AMD(restrict for ARM), Mint Linux, and Fedora."
- **Where:** `bootstrap.py::admit`, `launcher/`, `windows_compile.py` and `sim/host.py`. `sim/engine.py::EngineThread` keeps the window usable on Windows.
- **Guard:** `selftest/test_bootstrap.py::test_admission`, every selftest run on Windows as well, and `selftest/test_parts.py::test_engine_leaves_room_for_the_window`.
- **Ours:** the ESP32 emulators and the fast Uno processor are ready-made in `prebuilt`, so that nobody needs a compiler for them.

### An executable starts it, and its own setup misses nothing

- **Asked:** 2026-12-23, "Create an executable for Simulator too", and "CRITICAL: Add a dedicated bootstrap for this since the dependencies of this simulator project was a different kind so please make sure that this simulators' bootstrap won't miss a thing."
- **Where:** `bootstrap.py`, `bootstrap_window.py` and `launcher/`.
- **Guard:** `selftest/test_bootstrap.py`, and a start on a system with nothing installed.
- **Ours:** the large ESP32 compiler is offered and not forced.

### The setup window has its own design

- **Asked:** 2026-12-23, "Redesign bootstrap for simulator, don't make it the same as the MAIN. If you look on both main and lite bootstrap, they have different bootstrap designs so it should apply to Simulator too."
- **Where:** `bootstrap_window.py::Board` and `bootstrap_window.py::SetupWindow`. `launcher/windows.cs` draws the small window before it in the same colors.
- **Guard:** `selftest/test_bootstrap.py::test_window`.
- **Ours:** the circuit board, its colors from the simulator's icon, and a light and a dark version that follow the saved theme.

### Charge flow stays as it was left

- **Asked:** 2026-12-23, "Add remember state for Charge Flow checkbox even if restart."
- **Where:** `gui/main_window.py::MainWindow._set_charge_flow`, kept in `gui/theme.py::saved_settings`.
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
