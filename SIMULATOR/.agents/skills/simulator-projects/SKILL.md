---
name: simulator-projects
description: The .mcusim project file of MCU Simulator, opening older projects, sketch import, undo and redo, and copy and paste. Read before changing anything that is saved, renamed or loaded.
---

# Projects

A project is a folder of its own, separate from the sketch projects of MCU Flasher:

```text
Two Boards/
  Two Boards.mcusim           the circuit, both arrangements, and which board runs which sketch
  sketches/
    Sender/Sender.ino         an ordinary sketch project for one board, with all its files
    Receiver/main.py          another one, in MicroPython
  .components/sd_card/        the files of parts, only when one was used, see `sim/part_files.py`
  .mcu_simulator/             only when the AI tab was used, see `simulator-assistant`
```

A Ghost Sketch has no folder until the person saves it. When the AI tab opens, `gui/sketch_project.py::GhostFolder` gives it one in the app's cache, and `gui/sketch_project.py::GhostFolder.publish` moves the work to the folder that the person chooses.

Every board has its own sketch folder, and no two boards share one, so an edit never reaches two boards. A person includes a sketch by copying it in. The original stays as it is. MCU Flasher opens each folder under `sketches` like any other sketch, and a person can copy one back from there.

A new board starts with an empty Arduino C++ sketch that has the board's name, from `gui/uno_sketch.py::empty_sketch`, such as ESP32-S3.ino in the folder ESP32-S3. The folder names a sketch, because the main file of a MicroPython sketch is always main.py: use `gui/sketch_project.py::Sketch.title`, never the stem of the main file. An included sketch keeps its own name. When it takes the place of an empty one, `gui/board_sketches.py::drop_replaced` removes that folder at the next save, and only if nobody wrote in it.

**A project that opened yesterday must open tomorrow.** People keep these files.

## Reading and writing

- `gui/schematic.py::snapshot` writes and `gui/schematic.py::load` reads. `gui/schematic.py::circuit_snapshot` and `gui/schematic.py::restore_circuit` do the same for the circuit alone, and undo uses them too.
- `gui/schematic.py::save` replaces the file only after everything was written, so a crash cannot leave half a project.
- `gui/projects.py::ProjectPicker` opens at launch and from the Project button. It is MCU Flasher's own project window with all of its tabs, and takes every sketch project but a PLC one. Recent and Cloud list simulator projects first and sketches after them; a sketch opens as a copy in a new project. When a project is open it asks for this window or a new one, which is another window of the same program.
- `gui/projects.py::cloud_service` is the one Cloud sign-in of the program. The project window, `gui/projects.py::CloudDialog` and Secret Keys share it.
- `gui/autosave.py::AutoSave` saves every `gui/autosave.py::SECONDS` seconds. It comes round with the window's readings, so it needs no timer of its own, and takes its snapshot between two events, never inside a command or a drag. A thread writes it, so nothing waits for the disk. `gui/schematic.py::save` rests now and then there, or the window would wait for Python's lock.
- Windows refuses to replace a file while another program reads it, such as a virus scanner or OneDrive. `gui/schematic.py::save` tries again for half a second before it says that the project is not saved.
- What came into the project from outside is never written over: `gui/sketch_project.py::ProjectFolder.replacing` looks once more in the moment of the change, and `gui/sketch_project.py::ProjectFolder.changed` does not take our own save for somebody else's. Call `gui/autosave.py::AutoSave.finish` before anything that moves the project or writes its circuit.
- `gui/main_window.py::MainWindow._save_code` with `quiet` opens no window, leaves alone what another app changed, and does not answer the question about a new board's language.
- A project without a folder has one file with everything in the app's cache, held by a lock. `gui/autosave.py::recover` finds those whose window ended without a word.
- `gui/board_sketches.py::settle_left` runs with each save. It gives a folder to the sketches that were kept from deleted boards, and moves the unwanted ones to the project's bak folder. `gui/board_sketches.py::came_back` undoes both when undo brings the board back.
- Projects downloaded from the Cloud are in Cloud/SIMULATOR. A path from before December 2026 may lack that folder, so saved paths go through `current` of `../main/core/cloud_folders.py`.
- `gui/projects.py::open_project` opens a project folder, a .mcusim file, or a sketch in any language of `gui/languages.py`. A sketch is copied into a new project with a board that takes it, from `gui/projects.py::ProjectPicker.board_for`, which is unsaved until the person saves it. When a saved project has a copy of that sketch already, that project opens instead. Only when the sketch came back from the Cloud with another circuit than that project has, seen by the digest that `gui/board_sketches.py::remember_project` notes, it opens as a new project, with a word about it.
- `gui/projects.py::new_project` is an empty map. This is an owner's rule.
- `gui/sketch_project.py::ProjectFolder` is the folder. `gui/sketch_project.py::ProjectFolder.add` copies a sketch in with its other files and its sealed Secret Keys.
- `gui/board_sketches.py::fill_menu` is the menu above a board's code: choose a sketch of the project, start a new one, or include one from outside. `gui/board_sketches.py::copy_of` remembers which copy came from which original.
- `gui/sketch_project.py::SketchFolder` reads and writes one sketch folder. MCU Flasher can save the same files at any time, so `gui/sketch_project.py::SketchFolder.merge` keeps both sides' changes. Never write a file whose text did not change.
- `gui/sketch_project.py::belongs` says which files the Sketch page shows, and `gui/sketch_project.py::is_web_bundle_file` which of them go after the divider.

## Beside MCU Flasher

MCU Flasher can have an original open, or a sketch inside the project. `../main/core/simulator_link.py` is the only code between them.

- `gui/main_window.py::MainWindow._look_at_folder` looks for other saves every second, off the window's thread. Changes that do not collide are taken over at once. A question waits until this window is in front.
- The same check looks at the originals. A copy that nobody changed follows newer code from MCU Flasher. For a changed copy the person is asked.
- Every write in `gui/sketch_project.py::SketchFolder` notes its text first. MCU Flasher then refreshes its tab. Without the note it takes the save for an AI edit and asks for a review.
- A circuit replaced on disk, such as by a cloud pull, is loaded again by `gui/main_window.py::MainWindow._take_circuit`.
- One project opens in one simulator window. Opening it again shows that window.
- `main.py` takes a sketch folder, a main file or a .mcusim file as its argument. The executables pass it on.

## Through the Cloud and back

The Cloud carries the .mcusim byte for byte, as text of at most 1 MiB, with the code and the web files of each sketch. So whatever changes on the way changes when the file is written or read, or because another file opens. Three things did, until January 2027:

- **The place of a part is where its picture starts, before it is turned or flipped around its middle.** So a part that takes another size has to turn around its new middle at once, which `gui/canvas_items.py::PartItem._take_shape` does. An item that lays out its pins anew in `refresh` without it stands in another place when the project opens again, out of its holes and with other ways for its wires. `gui/schematic.py::_stand_as_saved` puts the parts of files from before that back, as far as their wires or the holes tell where they stood.
- **A project has one circuit file.** A pull brings it under a new name when the project was renamed on another computer, and takes the old one away. `gui/sketch_project.py::ProjectFolder.follow` goes on in the new file, and no save writes the old name again. Two circuits in a folder from an earlier version are told to the person when the project opens.
- **A project that was uploaded from here is this computer's copy**, also outside the Cloud folder: `gui/projects.py::_ProjectCloudPanel._working_folder`. The Cloud tab asks about it when it differs, and never downloads a second one, which would be as old as the last push.

## Shared by an ID

A project in the Cloud gets IDs such as `mc-flshr-simul-AbCd2345` from `../main/core/shared_sketches.py`, and a sketch gets `mc-flshr-sktch-` ones. `gui/projects.py::ProjectPicker` opens both kinds: `_shared_kinds` says so, while MCU Flasher's own window sends a project's ID here. The copy is an ordinary folder in `SHARED`, beside `Cloud`, without a Cloud link, and its .mcusim has the folder's name. It then opens as if it was chosen on the Existing tab, so a sketch asks for its board.

## Versions

- `gui/schematic.py::PROJECT_VERSION` is the newest. All earlier versions still open.
- Version 5 names the sketch folder of each board. Version 4 left the first board's sketch to the folder around it, and versions 1 to 3 have all sketches inside the file. Those three still open, and saving them makes a project folder.
- A circuit without `pitch` is from before all parts had one scale. `gui/schematic.py::_make_room` spreads it out, so that the larger parts do not cover each other, and moves a part that would slip into a breadboard's holes.
- Version 1 positions are moved to the grid when the file opens.
- `drawings` counts how often parts got their pins in other places, see `gui/schematic.py::DRAWINGS`. Raise it with each such change, and bring older files along.

## What may change

- **A new property:** give it a default in its `sim/parts/base.py::PropDef`. Old files then take the default. Choose the default so that an old circuit behaves as before.
- **A narrower limit or a removed choice:** old files with the old value stop opening. Convert the value first, the way `gui/schematic.py::_read_parts` drops the old servo range.
- **A removed property:** a file that still has it stops opening. Drop the name while reading, in the same place.
- **A part's kind, a pin name, a property name or a board key:** never rename. They are in every file.
- **A new field:** make it optional when reading, and write it only when it differs from the default.
- **A new layout that an older app would misread:** raise the version and keep reading the older ones.

## Trigger keys

A part or board with keys of the keyboard has a field `keys`, such as `{"pressed": "Q"}`: the names of its `gui/canvas_items.py::Keyed.controls`, each with a name from `gui/trigger_keys.py::key_from`. `gui/schematic.py::_read_keys` checks them, and the first of two controls with the same key keeps it. Without keys there is no field, and an app from before leaves it alone.

## A file is not trusted

A project can come from anyone. Every value is checked for type, range and size before use, and a bad file gives a plain message and leaves the open project as it was. See `gui/schematic.py::_valid_property`, `gui/schematic.py::FILE_LIMIT` and `gui/schematic.py::TRACE_POINT_LIMIT`. Check new fields the same way. Never run or evaluate anything from a file.

## Undo, copy and unsaved work

- Each edit takes a snapshot through `gui/main_window.py::MainWindow._record_edit`. Anything that belongs to the circuit must be in that snapshot, or undo will lose it.
- Deleting a board and undoing it brings its sketch back.
- `gui/main_window.py::MainWindow._confirm_project_change` asks before unsaved work is lost.
- `programs` holds the memory of each ATtiny, in base64, because a real chip keeps it without power. A project without it is from before, see `simulator-sketches`.
- Damage, readings and running programs are never saved. A project always opens stopped and whole.

## Checks

`selftest/test_wiring.py::check_schematic_file` for saving and older versions, `selftest/test_wiring.py::check_circuit_history` for undo, `selftest/test_wiring.py::check_project_choices` for unsaved work, `selftest/test_wiring.py::check_resized_parts` for parts that take another size, `selftest/test_cloud.py` for the way through the Cloud to another computer and back, and `selftest/test_projects.py` for project folders, older files, saves from MCU Flasher, the project window, file tabs and Resources. When you change the format, add a small older project to the first one.
