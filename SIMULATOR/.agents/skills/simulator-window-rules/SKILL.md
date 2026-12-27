---
name: simulator-window-rules
description: The owner's own decisions about the window of MCU Simulator, such as its tabs, the Inspector, the serial monitor, the editor, the AI tab, Print and the look, each with their words, the code and the test that holds it. Read before any change to the window, and add new decisions about it here.
---

# What the owner decided about the window

This is a part of `simulator-user-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### Four tabs hold everything: MCU, Inspector, Components and AI

- **Asked:** 2026-12-22, a top tab MCU with a row of board tabs, where each board has its own sketch, serial and so on, and a tab Components: "This will hold and contain all components". On 2026-12-24: "Copy the AI on MCU Flasher MAIN and add it on together with Components and MCU TABS." On 2026-12-25: "Move the Inspector TAB together with MCU, AI, and Components."
- **Where:** `gui/main_window.py::MainWindow._build_ui`, `gui/board_tabs.py::BoardTabs`, `gui/component_library.py::ComponentLibrary` and `gui/assistant.py::AssistantPage`.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** clicking a board on the canvas opens its tab under MCU. Clicking a part, and dragging anything, leaves the tabs alone.

### A chosen part shows its card on the map, and the Inspector stays where it is

- **Asked:** 2026-12-25, "It was disturbing that the Inspector will get the focused when users clicked an component, please don't do that", with a picture of Tinkercad: "see that container display on the top showing the selected component info? That's more like it."
- **Where:** `gui/part_card.py::PartCard` and `gui/main_window.py::MainWindow._selection_changed`.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** the card floats at the top right of the map with the part's readings, controls and properties, and takes the left corner when the part lies under it. An Inspector that is open already scrolls to the part. Play clears the selection, so the card closes until the next click.

### The card of a chosen part shows everything on it

- **Asked:** 2026-12-27, with a picture of the SD card's card, whose fields, path and current were cut off at its right edge: "Not Optimized, work on responsiveness for this."
- **Where:** `gui/part_card.py::PartCard._room` gives it a share of the map's width, `gui/panels.py::SteadyLabel` never asks for more, and `gui/readouts.py::_path` lets a long path go on in the next line.
- **Guard:** `selftest/test_wiring.py::check_part_card`, with every kind of part.

### The Inspector follows the chosen board and shows its parts

- **Asked:** 2026-12-22, about the part Inspector under the library: "Why does the inspector on Components TAB?" Since 2026-12-25 it is a tab of its own.
- **Where:** `gui/main_window.py::MainWindow._sync_inspector` fills it, `gui/inspector.py::boards_by_part` decides which parts belong to a board, and `gui/main_window.py::MainWindow._inspect` lets an open one follow a click.
- **Guard:** `selftest/test_wiring.py::check_panel_tabs`.
- **Ours:** a part wired to several boards is listed under each. Wireless parts and parts without a board have headings of their own, and without any board it lists all parts.

### Circuit, Schematic and Components are three views, and Print makes a PDF of them

- **Asked:** 2026-12-25, with a picture of a row of round tabs, "Make the tabs for the Simulator and Schematic like this and add the Components with a decent table design. On the same row of this, at the very end of the tab containes [...] please do add a "Print" button - this let you present a window that shows a checkboxes where user can choose what is included on the PDF file", with "header and footer with page number, save as pdf always - generate a new folder on '_MCUFlasherByNaph_src' named 'Exports' and save it there."
- **Where:** `gui/parts_table.py::PartsTable`, `gui/printout.py::PrintDialog`, `gui/printout.py::save_pdf` and `gui/printout.py::exports_folder`.
- **Guard:** `selftest/test_wiring.py::check_views`.
- **Asked:** 2026-12-25, about a PDF, "the component table were cutted and not full." `gui/printout.py` now lays out each page for its own direction, and the guard reads the page sizes.
- **Asked:** 2026-12-26, "Everytime the user exports the pdf of the project let them choose if on the default folder or another directory." The same window asks for it each time and starts at the default folder.
- **Ours:** the table counts equal parts in one row. A PDF never replaces an older one, and the schematic in it is drawn as lines, so it stays sharp.

### The workspace on the right slides away

- **Asked:** 2026-12-25, with a picture of a slim handle, "Add this, so if the user wants to hide the workbench aside for a while with sliding animation/transition."
- **Where:** `gui/drawer.py::Drawer`.
- **Guard:** `selftest/test_wiring.py::check_views`.
- **Ours:** where the system turns animations off, it moves at once.

### One calm grey, light or dark, and a sun and moon button that switches it

- **Asked:** 2026-12-25, with a picture of soft grey panels with raised and pressed-in parts: "the all out redesign of the whole simulator GUI/Frontend/UI&UX : See attached image just for INSPO and not actually the same placement of components, leave everything it is right now and just redesign the whole Simulator GUI app using that inspo. With that said, remove the frost, smoke, and solarize options and just plain light and dark mode on a toggle button of sun and moon."
- **Where:** `gui/palette.py` has the colors, `gui/look.py::stylesheet` and `gui/look.py::install` draw with them, `gui/top_bar.py::ThemeToggle` is the button and `gui/theme.py::saved_theme` reads the choice.
- **Guard:** `selftest/test_gui.py::check_look` and `selftest/test_gui.py::check_toggle`. Look at it with `selftest/screenshot.py`.
- **Ours:** the dark look, the near-black dock on the toolbar and the font Figtree. A main button is a dark key, a quiet one has a dotted outline, a field is a well, and what is chosen is a pale pill. Someone who had Solarized gets dark. MCU Flasher's own windows that the simulator opens get this look here, and MCU Flasher keeps its own.

### The chosen page has a filled shape, and no line under it

- **Asked:** 2026-12-25, about the pages of a board, "Redesign the selected/focus underscore, please use other indicator."
- **Where:** `gui/look.py::stylesheet`.
- **Guard:** No test yet, because it is about looks. Compare a picture from `selftest/screenshot.py`.

### A wire has ten colors to choose from, and each person can change the list

- **Asked:** 2026-12-25, "rework the wire selector, make a 10 list colors of your choice base on the most use a simulators [...] add an edit button below where user can add more on the list or edit the existing one or maybe delete some."
- **Where:** `gui/wire_colors.py::DEFAULTS`, `gui/wire_colors.py::add_menu` and `gui/wire_colors.py::WireColorsDialog`.
- **Guard:** `selftest/test_wiring.py::check_wire_colors`.
- **Ours:** the colors of jumper wires and resistor bands. The list belongs to the person, for all projects. Wires keep the color they have.

### Components are grouped by category, and one filter chooses a category

- **Asked:** 2026-12-25, "Rework components section per category and the filter."
- **Where:** `gui/component_library.py::CATEGORIES` and `gui/component_library.py::FILTERS`.
- **Guard:** `selftest/test_wiring.py::check_component_library`.

### The AI controls the whole simulator

- **Asked:** 2026-12-24, "This AI must be able to edit codes just like on the MAIN and can do wiring and even place components - more on to that, it should have full access on compile and upload on simulator to monitor if the provided code by them were working as intended, it can read the inspector and serial monitor and even screenshot the whole simulator map and schematic as well. Lastly, add the skills needed so that AI will be aware on what are their permission and control across the project."
- **Where:** `gui/assistant.py::AssistantPage` shows MCU Flasher's own assistant panel, `gui/assistant_commands.py::Commands` does what it asks for, and `assistant/AGENTS.md` with the skills beside it says what it may do. See `simulator-assistant`.
- **Guard:** `selftest/test_assistant.py::check_session` and `selftest/test_assistant.py::check_instructions`.
- **Ours:** it asks through a program named `sim`. It cannot open, rename or delete a project.

### Assistants never touch the Simulator's own files

- **Asked:** 2026-12-25, with a picture of an assistant that asked for permission to change the app: "Some AI are intending to touch the Simulator source folder and we don't want that".
- **Where:** `assistant/AGENTS.md`, `assistant/skills/mcu-simulator/SKILL.md` and the last line of `sim help`.
- **Guard:** `selftest/test_assistant.py::check_instructions`.
- **Ours:** this is a rule that assistants read, and not a lock, because an assistant may run any command on the computer. An assistant that meets something the app cannot do says so and names what works.

### Assistants wire parts the way a real bench needs it

- **Asked:** 2026-12-25, "Add skills for AI when it comes in using components, AI decides to put Push Button without a pull-up/pull-down resistor and that is impractical procedure - not just that and on some other things too."
- **Where:** `assistant/skills/simulator-parts/SKILL.md`, and `gui/assistant_commands.py::_in_practice`, which repeats its lines in the answers of `sim parts KIND` and of the first `sim add KIND`.
- **Guard:** `selftest/test_assistant.py::check_instructions`, which wants an entry for every part and board, and `selftest/test_assistant.py::check_session`.
- **Ours:** a button gets a real 10 kΩ resistor, and `INPUT_PULLUP` alone only when the person asks for it. What the Simulator does not need but a real circuit does, the assistant adds or names.

### The AI tab works on a Ghost Sketch

- **Asked:** 2026-12-25, "Users should be able to use the AI TAB even if they are working on an ghost sketch."
- **Where:** `gui/sketch_project.py::GhostFolder`, `gui/main_window.py::MainWindow._keep_in_ghost_folder` and `gui/sketch_project.py::GhostFolder.publish`.
- **Guard:** `selftest/test_assistant.py::check_ghost`.
- **Ours:** the unsaved project gets a folder in the app's cache when the AI tab opens. Saving moves the work into the chosen folder, and closing without saving removes it.

### Leaving an assistant shows the list of assistants

- **Asked:** 2026-12-25, "Let's revise how '/exit' works on AI CLI, instead of restarting it just make it return to the AI CLI selection and then dispose that session."
- **Where:** MCU Flasher's own panels, which this window uses: `../main/qt/posix_ai_panel.py`, `../main/qt/ai_panel.py` and `../src/modules/dedicated_AI.py`.
- **Guard:** No test yet in this folder, because the panels are MCU Flasher's. `../direct/verify_ubuntu_ai_panel.py` and `../direct/verify_assistant_startup.py` check them there.
- **Ours:** `/quit` and Ctrl+D count too. Only an assistant that crashed starts again by itself.

### The assistant's terminal belongs to the window

- **Asked:** 2026-12-24, "I need you to rework the CLI AI", with a picture from Windows of a white, square terminal in the dark Solarized window.
- **Where:** `gui/windows_assistant.py::WindowsAssistant` and `gui/assistant_terminal.py::install`.
- **Guard:** `selftest/test_assistant.py::check_windows_terminal`.
- **Ours:** we read this as the look: this window's light or dark look, round edges, and a change of it while it runs. On Linux it already was like this.

### The assistant's terminal is as quick as VS Code's

- **Asked:** 2026-12-25, "AI CLI on AI TAB was not properly optimized so please double check if it was good already?. Optimize the AI CLI for windows".
- **Where:** `mcuTerminalEngine` in `../src/editor/terminal_links.js` chooses how it is drawn, and `../src/modules/dedicated_AI.py` carries the text.
- **Guard:** `selftest/test_assistant.py::check_windows_terminal` and MCU Flasher's `../direct/verify_terminal_scroll.py`.
- **Ours:** it is xterm.js, the engine of VS Code. WebGL draws it only on a PC with a graphics card. Without one, a busy dark screen went from about 7 to 60 pictures a second on the Windows test PC. A key shows after 2 to 3 ms.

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

### A page fills its panel, and every scrollbar looks like the app's own

- **Asked:** 2026-12-25, with a picture of a formatted note beside an empty strip, "Look at that empty space floating - rework the scrollbards to align the APP GUI Design."
- **Where:** `gui/code_editor.py::CodeEditor.event` keeps Monaco as large as the page, and `gui/code_editor.html` draws its scrollbars like `QScrollBar` in `gui/look.py`.
- **Guard:** `selftest/test_editor.py::check_monaco`.

### The Sketch page opens all files of the project, like MCU Flasher

- **Asked:** 2026-12-23, "Rework the Sketch TAB, do it just like how does MAIN have it - support the variety of files of the ff.: .c, .cpp, .h, .hpp, .ino, .md(with preview mode too), .txt, .html, .js, and .css". And "Just like the MCU Flasher MAIN, add a divider for WEB Bundles."
- **Where:** `gui/sketch_project.py::belongs` lists them, and `gui/uno_sketch.py::SketchFiles` shows the tabs, with the Web Bundle after a divider.
- **Guard:** `selftest/test_projects.py::check_tabs`.
- **Ours:** new files go into the same folders as in MCU Flasher, and a deleted file is kept in the project's bak folder.

### The sketch list looks like MCU Flasher's menus and is as wide as its box

- **Asked:** 2026-12-24, "Rework the dropdown box and make it just like on the MAIN liquid-glass menu and please make the combobox and menubox on the same width."
- **Where:** `gui/uno_sketch.py::SketchChoice` with MCU Flasher's GlassMenu.
- **Guard:** `selftest/test_projects.py::check_board_names`.

### Resources shows installed libraries and the library index, and no boards

- **Asked:** 2026-12-23, "Add the 'RESOURCES' button on simulator so that users can download libraries from there - REMAKE IT AND IT SHOULD ONLY SHOW INSTALLED LIBRARIES AND LIBRARIES INDEX ONLY AND NOT THE BOARD". On 2026-12-25: "Remove the choices for downloading board/library if they want it zipped or extracted - always proceed on the default which is extracted (ALL APPS - MAIN, LITE, & SIMULATOR)."
- **Where:** `gui/resources.py::Resources`, with the download in `../main/qt/package_browser.py`.
- **Guard:** `selftest/test_projects.py::check_resources` and `../direct/verify_package_browser.py`.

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

### A component's picture fits its cell

- **Asked:** 2026-12-25, with a picture of an HC-SR04 that was cut off: "Make sure that components fit on their container on Component Table."
- **Where:** `gui/component_library.py::_thumbnail`, for the cards and for `gui/parts_table.py::PartsTable`.
- **Guard:** `selftest/test_wiring.py::check_whole_pictures`.

### The cards fill the Components panel

- **Asked:** 2026-12-22, "How do we handle this certain graphics issue for components section?" We read this as the empty strip beside the cards.
- **Also:** 2026-12-26, "resizing the side panel make the whole app almost crashed due to too much lagging - we can make it as is 3 components per row. If you can optimize it the it would be the best!" So a row always has three cards, and dragging the edge costs next to nothing.
- **Where:** `gui/component_library.py::_Rows`, which lays a card out as it is painted.
- **Guard:** `selftest/test_wiring.py::check_board_tabs_and_cards` and `selftest/test_wiring.py::check_library_resizing`.

### The Pins page is steady and easy to read

- **Asked:** 2026-12-22, "the Pins tab" was "consistently resizing due to consistent changing value of pwm", and "Even that table was hard to understand".
- **Where:** `gui/pins_panel.py::PinsPanel` keeps fixed rows and columns, and `gui/pins_panel.py::pin_reading` puts a pin into words.
- **Guard:** `selftest/test_wiring.py::check_power_and_pins`.
- **Ours:** used pins come first with the part they are wired to, PWM shows a bar, and unused pins are dimmed. Every changing readout in the app follows the same rule and must not move the things around it.
