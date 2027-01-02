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

Here are the rules about building, running and projects. The others have their own skills:

- `simulator-window-rules`: the tabs, the Inspector, the serial monitor, the editor, the AI tab and the look
- `simulator-map-rules`: the map and boards
- `simulator-wire-rules`: wires, joints and the schematic
- `simulator-circuit-rules`: current, power and damage
- `simulator-part-rules`: the parts themselves
- `simulator-look-rules`: how parts look
- `simulator-device-rules`: displays, WiFi and Bluetooth
- `simulator-app-rules`: systems, setup, speed and how to work on the app

## Play, compile and upload

### Play starts fast, and Compile & Upload loads the simulated board

- **Asked:** 2026-12-22, "It takes a while before the simulator starts when I hit play", and "compile and run should now compile and upload to the simulator MCU".
- **Where:** `gui/build_cache.py::Firmware` returns an unchanged build at once, `gui/main_window.py::MainWindow._request_run` builds only what changed, and `gui/main_window.py::MainWindow._upload` loads one board.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_builds.py::check_stored_builds`.
- **Ours:** an upload restarts only that board, waits for Play when the simulation is stopped, and a failed build leaves the old program running.

### Each board has its own Build Console, and a card on the map lists how every build went

- **Asked:** 2026-12-24, "Move the build console on its dedicated tab per board", and "Add a floating card/window on the lower most left and the whole list of build consoles across the boards that exist on the simulation", with Compiling and a spinner in orange, Compilation Successful in green, and for Compilation Error in red a "PopUP window without decoration notifying user that this certain board has compilation issues and let them check the Build Console of this certain board." On 2026-12-25, about the card: "Don't make this clickable instead make the alignment and order aligned just like in table but invisible, and on top of that there should be an close button 'x'."
- **Where:** `gui/build_status.py::BuildCard`, `gui/build_status.py::BuildNotice`, and `gui/uno_sketch.py::ArduinoSketchPanel` has the page. `gui/main_window.py::MainWindow._open_build_console` opens it.
- **Guard:** `selftest/test_builds.py::check_play_and_upload` and `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** the closed card comes back with the next build. A board whose sketch was not built says Not compiled, and boards of one kind show their number. The window does not come up while the assistant builds, because it reads the console itself.

### Reset clears the Build Console and the Serial Monitor of every board

- **Asked:** 2026-12-24, "When Reset was clicked make sure that build console and serial monitor for all available MCU were cleared."
- **Where:** `gui/main_window.py::MainWindow._reset`.
- **Guard:** `selftest/test_builds.py::check_play_and_upload`.
- **Ours:** the card keeps Compilation Successful, because that build is the one that runs. An error goes, because its text went.

### Secret Keys work in the simulator

- **Asked:** 2026-12-23, "Oh I almost forgot, the secret keys should be accessible to SIMULATOR too." Later that day, about its button: "THE SECRET KEY BUTTON WAS HUGE! FIX IT."
- **Where:** `gui/main_window.py::MainWindow._open_secret_keys` opens MCU Flasher's own window, and `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` gives the keys to a build. `gui/uno_sketch.py::SketchFiles` has the button, a key no larger than the file tab.
- **Guard:** `selftest/test_builds.py::check_secret_key_builds` and `selftest/test_uno_sketch.py::check_secret_keys`.

## Projects

### A simulator project is a folder of its own, with a sketch project for each board

- **Asked:** 2026-12-24, "Per board sketch should have a different sketch project folder on the simulator", "this Simulator Project folder is now separated from the actual sketch project, and to add them or use them on a simulator - they need to include them on the actual project folder dedicated for Simulator to use, you decide how the directory work inside the simulator project folder". This replaces the rule of 2026-12-23 that a circuit lives beside the sketch of MCU Flasher.
- **Where:** `gui/sketch_project.py::ProjectFolder` and `gui/sketch_project.py::BoardSketch`. `gui/board_sketches.py::fill_menu` lets a person choose the sketch of a board.
- **Guard:** `selftest/test_projects.py::check_board_folders`, `selftest/test_projects.py::check_original_sketch` and `selftest/test_projects.py::check_old_files`.
- **Ours:** the layout is in `simulator-projects`. Including a sketch copies it, so the original never changes. No two boards share a folder. Circuits from before still open, and saving them makes a project.

### A new board's sketch has the board's name, and an existing sketch keeps its own

- **Asked:** 2026-12-24, "Rename the sketch main file for each board, make it their board name like Arduino-UNO-R3.ino or ESP32-S3.ino. If it was fetch from an existing sketch project then use that as is", and "overwrite the default board name on the main sketch file and replace it with the selected one."
- **Where:** `gui/uno_sketch.py::empty_sketch` names it, and `gui/board_sketches.py::drop_replaced` removes the empty one that a fetched sketch replaced.
- **Guard:** `selftest/test_projects.py::check_board_names`.
- **Ours:** a second board of the same kind gets `-2`. Only a sketch that nobody wrote in is removed, and only when the project is saved. Projects from before keep their names.

### An original sketch is never touched

- **Asked:** 2026-12-24, "When opening a sketch, does it copy that sketch then save it with the same simulator project folder? If so then make it like that so the original code won't be touched and if the user wants it then they can just fetch it from the simulator project folder to their own sketch project folder."
- **Where:** `gui/sketch_project.py::ProjectFolder.add` makes the copy. `gui/main_window.py::MainWindow._open_secret_keys` saves the project first, so that keys go into the copy too.
- **Guard:** `selftest/test_projects.py::check_original_sketch` and `selftest/test_projects.py::check_board_names`.

### The project window is MCU Flasher's

- **Asked:** 2026-12-23, "Just like on MCU Flasher MAIN, copy how does Open Project window work and do that too", "Accept it just like how the MCU Flasher MAIN accepts it", and "Rework the 'Open Project' of Simulator and make it exactly how the MAIN Open Projects work."
- **Where:** `gui/projects.py::ProjectPicker`.
- **Guard:** `selftest/test_projects.py::check_picker` and `selftest/test_projects.py::check_cloud_picker`.

### The project window has round corners and no title bar

- **Asked:** 2026-12-25, "As for project selector for ALL APP (LITE, MAIN, & SIMULATOR) make the window undecorated and have it on rounded endge. Just like the bootstrap."
- **Where:** `gui/projects.py::ProjectPicker` has it from MCU Flasher's `../main/qt/project_dialog.py` and `../main/qt/frameless.py`.
- **Guard:** `selftest/test_projects.py::check_picker` and MCU Flasher's `../direct/verify_projects.py`.
- **Ours:** any empty part drags the window, its edges resize it, and **Close** is at the bottom right, beside Save Project when a project is open.

### Saving starts in Documents

- **Asked:** 2026-12-27, "Bug on Simulator 'Save Sketch': Persist and keep the start directory for saving on 'Documents' folder."
- **Where:** `gui/projects.py::default_parent`.
- **Guard:** `selftest/test_projects.py::check_places`.
- **Ours:** the place of the last project no longer matters. The folder is the system's own Documents, also when it has another name or was moved. Another folder can still be chosen each time.

### Deleting a board asks about its sketch

- **Asked:** 2026-12-27, "Always prompt a warning window if the user will delete a MCU Board on the simulator and ask if the sketch code on it should be kept or not so that it can be used by anothe board if so."
- **Where:** `gui/main_window.py::MainWindow._ask_delete_part` and `gui/board_sketches.py::may_delete_board`.
- **Guard:** `selftest/test_projects.py::check_deleting_a_board`.
- **Ours:** a kept sketch stays in the list on the Sketch page of every other board. A deleted one goes to the project's bak folder with the next save, so it can be taken back. Undo brings a board back with its sketch in both cases. An assistant that deletes a board gets no window, and its sketch folder stays.

### Cloud has a button in the top bar

- **Asked:** 2026-12-27, "Add Cloud button on simulator too for user control if they want to upload/push/pull and such." The same day: "When I open cloud TAB, there was already a selected sketch and please don't do that."
- **Where:** `gui/projects.py::CloudDialog` and `gui/main_window.py::MainWindow.show_cloud`.
- **Guard:** `selftest/test_projects.py::check_cloud_button` and `selftest/test_projects.py::check_cloud_picker`.
- **Ours:** it is about the open project, like MCU Flasher's button: Upload, then Push, Pull and Versions. **All cloud projects…** leads to the Cloud tab. No list chooses a row by itself, here or in MCU Flasher.

### A project comes back from the Cloud as it was saved

- **Asked:** 2027-01-01, "When the Simulator was pushed on the cloud, the placement and wiring becomes messed up when it was called again sometimes."
- **Where:** `gui/canvas_items.py::PartItem._take_shape`, `gui/sketch_project.py::ProjectFolder.follow` and `gui/projects.py::_ProjectCloudPanel`. `simulator-projects` says what went wrong.
- **Guard:** `selftest/test_cloud.py` and `selftest/test_wiring.py::check_resized_parts`.

### The Cloud folder has MCU and SIMULATOR

- **Asked:** 2026-12-27, "Reorganize the Cloud folder with two types now: - SKETCH - SIMULATOR". On 2026-12-29: "On the src folder for cloud, please separate the Simulator Project Sketch to the MCU Project Sketch: - MCU - OS - OS.ino - SIMULATOR > SOMETHING LIKE THAT", and "I mean by default, for all - for the old versions that will download the new one, just add a function that will organize them all."
- **Where:** `../main/core/cloud_folders.py`, for MCU Flasher, MCU Lite and the Simulator.
- **Guard:** `selftest/test_projects.py::check_places` and `../direct/verify_cloud_folders.py`.
- **Ours:** what was in there moves once, when an app starts, each folder as a whole, and the saved lists follow. A project that is open at that start stays where it is, works there and moves at a later start. One whose new place is taken stays, and so does a folder that is no project.

### The icon tells who made it, and opens the developer's tickets

- **Asked:** 2026-12-27, "Add the Developer Ticket on Simulator too as well as the Disclaimer, Developer, description, and etc."
- **Where:** `gui/about.py::show_about` and `gui/about.py::show_tickets`.
- **Guard:** `selftest/test_projects.py::check_about`.
- **Ours:** as in MCU Flasher, one click on the icon opens About, and five quick ones the tickets, which ask the developer to sign in.

### Cloud and Recent have a section for simulator projects and one for sketches

- **Asked:** 2026-12-25, "there should be two sections for cloud, one is the core for simulators which stores the simulators project folder, and the other one is the sketch project cloud which the user can use directly to the simulator - this should work also even on local since on this simulator we should have per sketch on each board used."
- **Where:** `gui/projects.py::ProjectPicker` and `../main/core/cloud_sketch_service.py`.
- **Guard:** `selftest/test_projects.py::check_picker`, `selftest/test_projects.py::check_cloud_picker` and `../direct/verify_cloud_sketch_service.py`.
- **Ours:** a simulator project goes to the Cloud as a whole folder, with the sketch of every board. A sketch from either place opens as a copy in a new simulator project.

### The simulator and MCU Flasher work together

- **Asked:** 2026-12-23, "I want you to synchronize the MCU Flasher MAIN to MCU Flasher SIMULATOR. So the idea is when user was working on both simulator and flasher, the user may working on simulator to test the circuits and components and then flash it using the MAIN Flasher, so as much as possible we want them to work together on stable situation and functionality." Later that day: "Remove Flash Button from the Simulator, let the user open it from their end." On 2026-12-25: "Remove the Simulate button on MCU Flasher MAIN or even on LITE if there is."
- **Where:** `../main/core/simulator_link.py` holds what both apps share. Here it is `gui/main_window.py::MainWindow._check_folder` and `gui/sketch_project.py::SketchFolder.merge`.
- **Guard:** `selftest/test_projects.py::check_flasher_link`, `selftest/test_projects.py::check_original_sketch`, and MCU Flasher's `../direct/verify_simulator_link.py`.
- **Ours:** neither app has a button for the other. A sketch from the simulator's project window opens as a copy in a project, and the copy follows when MCU Flasher saves newer code. Play saves the code of every board, so MCU Flasher can open a board's folder and flash what was tested.

### Each board takes the languages that it takes on a bench

- **Asked:** 2026-12-29, "I just realize that microbit should be able to work on micropython too. More on this topic were the ESP32 should be working on both MicroPython and Arduino C++ while AVR Boards should be able to compile and run under both C and Arduino C++, right?" With an error about the micro:bit: "your MCU Simulator is using the Arduino nRF5 framework, not the native micro:bit DAL or CODAL framework." This replaces the rule of 2026-12-23, "For the meantime, this SIMULATOR project must only accepts Standard Arduino C++".
- **Where:** `gui/languages.py::languages` says what a board takes, and `gui/projects.py::ProjectPicker` and `gui/sketch_project.py::SketchFolder.open` what a project takes.
- **Guard:** `selftest/test_languages.py`, which with `--compile` builds and runs every language of every board, and `selftest/test_projects.py::check_picker`.
- **Ours:** the ESP32 boards take Arduino C++ and MicroPython, the Uno and the ATtiny Arduino C++ and plain C, and the micro:bit Arduino C++, its own C++ with `MicroBit.h`, and MicroPython. The names are MCU Flasher's. PLC projects stay in MCU Flasher. The micro:bit here is version 1, whose own runtime is Lancaster University's DAL. CODAL is the runtime of version 2, a board that the Simulator does not have.

### The language of a sketch is chosen before it starts, and then detected

- **Asked:** 2026-12-29, "Can we remove the C++/C dropdown box and have it automatically detected? Or better if before the user start the code there will ba a choice first aside from the project sketch selector, the user will choose if they want to start with C or C++ on the sketch and same goes for ESP32 C++/MicroPython and let AI have C++ as first choice when user ask for general help but it's still okay if user wants C or MicroPython then so be it."
- **Where:** `gui/uno_sketch.py::StartPage`, `gui/board_sketches.py::start_in` and `gui/board_sketches.py::NewSketch` ask, `gui/languages.py::language_of` detects, and `assistant/skills/simulator-sketch/SKILL.md` has the assistants' part.
- **Guard:** `selftest/test_languages.py::check_start`.
- **Ours:** the question takes the place of the editor on a new board's Sketch page. Play, an upload or an assistant's code answers it with Arduino C++. A saved project opens as it is, without the question. The micro:bit has three languages to choose from.

### The project saves itself every ten seconds

- **Asked:** 2026-12-30, "add auto-save every 10 seconds and when adding this might affect AI editing the simulator so make sure it auto save and AI placing some components won't collide and make the app freeze or such. This auto-save timer is default and cannot be turned off."
- **Where:** `gui/autosave.py::AutoSave`, with `gui/main_window.py::MainWindow._save_code` and `gui/sketch_project.py::ProjectFolder.replacing`.
- **Guard:** `selftest/test_autosave.py`.
- **Ours:** there is no switch for it. It waits while the mouse holds something, while a question is open and while an assistant tries places for the parts. The hint of the Project button says when the last save was, or why it failed, and then the title says **(not saved)** too. A project that was never saved gets no folder by itself: a copy waits in the app's cache, the project still asks at the end, and the next start offers the copy after a crash.

## Ideas the owner dropped

Do not bring these back unless the owner asks.

- Tabs for each MCU inside the Sketch tab. Called off on 2026-12-22 and replaced by the board tabs under MCU.

### The Cloud button tells a Cloud project from a local one

- **Asked:** 2026-12-30, "For Cloud Simulator Sketch Project, add a cloud icon so user will know if they are currently working on a local or cloud project."
- **Where:** `gui/main_window.py::MainWindow._show_place`. A project is in the Cloud when its folder has the link that an upload or a download leaves.
- **Guard:** `selftest/test_projects.py::check_cloud_button`.
- **Also:** 2026-12-30, with a picture of the "Local project" button in the title bar: "We already have Project and Cloud Button, why do we even need that Local Project button?" So there is no button for it, and none comes back.
- **Ours:** the cloud of the Cloud button has a check mark when the project is linked, and an arrow when it is only on this computer. Its hint says the same in words.

### Pause stops the time and opens the circuit

- **Asked:** 2026-12-30, "The simulation only pauses and not actually reset, meaning the status and configuration of every component will stay still and as it is." And: "User may add components, remove wires, or even replace or remove components without affecting the others as it is."
- **Where:** `gui/main_window.py::MainWindow._update_controls` opens the editing, `sim/engine.py::SimulatorEngine.change_circuit` exchanges parts and boards, and `sim/pinhub.py::PinHub.rebuild` with `keep` carries the rest over.
- **Guard:** `selftest/test_wiring.py::check_pause` and `selftest/test_own_core.py::test_edits`.
- **Ours:** what is new shows its values at once, and a new board runs from the next Play. A click or a trigger key works no button then, as when stopped, but one that is held can still come up. Undo takes back only the edit: a battery stays as empty as it is, and a deleted part comes back as it was.

### F keys run the circuit

- **Asked:** 2026-12-30, "Add shortcut keys for Play, Stop, Pause, Charge Flow,and Reset - ONLY F KEYS (E.g. F1)".
- **Where:** `gui/main_window.py::MainWindow._build_ui` and `gui/trigger_keys.py::NAMED`, which leaves these keys out.
- **Guard:** `selftest/test_wiring.py::check_run_keys` and `selftest/test_wiring.py::check_choosing_keys`.
- **Ours:** F5 plays, and pauses what runs, as before. F6 pauses, F7 stops, F8 resets and F9 is charge flow. Ctrl+R no longer resets. The tooltips name the keys.
