---
name: simulator-projects
description: The .mcusim project file of MCU Simulator, opening older projects, sketch import, undo and redo, and copy and paste. Read before changing anything that is saved, renamed or loaded.
---

# Projects

A project is an Arduino sketch folder with one JSON file beside the main sketch: OTA_TEST.ino and OTA_TEST.mcusim. That file holds the circuit, the arrangement of both views and the sketches of the other boards. The first board's sketch is the folder itself, so MCU Flasher and the simulator edit the same files.

**A project that opened yesterday must open tomorrow.** People keep these files.

## Reading and writing

- `gui/schematic.py::snapshot` writes and `gui/schematic.py::load` reads. `gui/schematic.py::circuit_snapshot` and `gui/schematic.py::restore_circuit` do the same for the circuit alone, and undo uses them too.
- `gui/schematic.py::save` replaces the file only after everything was written, so a crash cannot leave half a project.
- `gui/projects.py::ProjectPicker` opens at launch and from the Project button. It is MCU Flasher's own project window with all of its tabs, and takes only Standard Arduino C++. When a project is open it asks for this window or a new one, which is another window of the same program.
- `gui/projects.py::cloud_service` is the one Cloud sign-in of the program. The project window and Secret Keys share it.
- `gui/projects.py::open_project` opens a sketch folder, a main .ino file or a .mcusim file. A sketch without a circuit gets a new one.
- `gui/sketch_project.py::SketchFolder` reads and writes the folder. MCU Flasher can save the same files at any time, so `gui/sketch_project.py::SketchFolder.merge` keeps both sides' changes. Never write a file whose text did not change.
- `gui/sketch_project.py::belongs` says which files the Sketch page shows, and `gui/sketch_project.py::is_web_bundle_file` which of them go after the divider.
- MCU Flasher uploads the .mcusim file with the sketch, and renames it when the sketch is renamed. Both live in that app.

## Beside MCU Flasher

Both apps can have the same sketch open. `../main/core/simulator_link.py` is the only code between them.

- `gui/main_window.py::MainWindow._look_at_folder` looks for other saves every second, off the window's thread. Changes that do not collide are taken over at once. A question waits until this window is in front.
- Every write in `gui/sketch_project.py::SketchFolder` notes its text first. MCU Flasher then refreshes its tab. Without the note it takes the save for an AI edit and asks for a review.
- A circuit replaced on disk, such as by a cloud pull, is loaded again by `gui/main_window.py::MainWindow._take_circuit`.
- One sketch opens in one simulator window. Opening it again shows that window.
- `main.py` takes a sketch folder, a main file or a .mcusim file as its argument. The executables pass it on.
- The folder holds the first board's sketch, so that is what MCU Flasher uploads. Sketches of the other boards are only in the .mcusim file.

## Versions

- `gui/schematic.py::PROJECT_VERSION` is the newest. All earlier versions still open.
- A circuit with only the first board is still written in version 2, so an older app can read it. Several boards need version 3. Version 4 leaves the first board's sketch to the folder.
- Version 1 positions are moved to the grid when the file opens.

## What may change

- **A new property:** give it a default in its `sim/parts/base.py::PropDef`. Old files then take the default. Choose the default so that an old circuit behaves as before.
- **A narrower limit or a removed choice:** old files with the old value stop opening. Convert the value first, the way `gui/schematic.py::_read_parts` drops the old servo range.
- **A removed property:** a file that still has it stops opening. Drop the name while reading, in the same place.
- **A part's kind, a pin name, a property name or a board key:** never rename. They are in every file.
- **A new field:** make it optional when reading, and write it only when it differs from the default.
- **A new layout that an older app would misread:** raise the version and keep reading the older ones.

## A file is not trusted

A project can come from anyone. Every value is checked for type, range and size before use, and a bad file gives a plain message and leaves the open project as it was. See `gui/schematic.py::_valid_property`, `gui/schematic.py::FILE_LIMIT` and `gui/schematic.py::TRACE_POINT_LIMIT`. Check new fields the same way. Never run or evaluate anything from a file.

## Undo, copy and unsaved work

- Each edit takes a snapshot through `gui/main_window.py::MainWindow._record_edit`. Anything that belongs to the circuit must be in that snapshot, or undo will lose it.
- Deleting a board and undoing it brings its sketch back.
- `gui/main_window.py::MainWindow._confirm_project_change` asks before unsaved work is lost.
- Damage, readings and running programs are never saved. A project always opens stopped and whole.

## Checks

`selftest/test_wiring.py::check_schematic_file` for saving and older versions, `selftest/test_wiring.py::check_circuit_history` for undo, `selftest/test_wiring.py::check_project_choices` for unsaved work, and `selftest/test_projects.py` for sketch folders, saves from MCU Flasher, the project window, file tabs and Resources. When you change the format, add a small older project to the first one.
