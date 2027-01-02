# MCU Lite

A separate Rust desktop workbench with the main MCU Flasher's Python build and
device tools. All Lite source, launchers, assets and documentation belong to this
folder. Lite reuses the main build logic, and only saving in its **Code editor**
changes your sketches. Shared Developer Access and Bootstrap fixes live in the main sources. Shared
Bootstrap/release inventory code includes Lite and future public source files automatically.

![Lite workspace](assets/preview.png)

## Open Lite

- **Ubuntu:** open **MCU Lite** from All Apps (added by the installed
  MCU Flasher), double-click `UBUNTU` on x64 or `UBUNTU_ARM64` on ARM64, or run
  `./LITE-MODE/run.sh`.
- **Windows:** double-click `WINDOWS.exe`, or search for **MCU Lite** in
  Start once setup has run. `WINDOWS.cmd` is the build-and-launch fallback when
  the executable has not been built.

Keep `LITE-MODE` inside the main project's folder, beside `main/` and `src/`.
The launchers find their tools relative to themselves, so the complete project
can be moved. This checkout supplies Ubuntu x64, Ubuntu ARM64 and Windows x64
executables.

The first launch goes through the main application's Bootstrap for the runtime
and the board list, in its setup window, then opens Lite. Lite uses only that private Python
environment, never a Python installed on the computer. The worker does
not install into it.

The Rust GUI does not need Python GUI rendering or Qt WebEngine. The headless
backend still uses Qt Core through PySide6 Essentials.
Rust is needed to rebuild, not to use the supplied
native executables.

## Workbench

1. **Open sketch** appears when Lite starts without a sketch path. It offers your
   last sketch, so Enter reopens it. Use **Browse** to pick a folder, or enter a
   folder or source-file path. Choose **Open sketch** to confirm. Open an Arduino
   folder with a saved `.ino`, `.cpp` or `.c` file, or a MicroPython folder
   with `main.py` at its root. You can also drop a folder or source file into the workspace.
   Edit it in the **Code editor** tab, or save in your usual editor: Lite refreshes
   the open sketch in the background while idle. **Recent sketches** and
   the Open sketch dialog retain your 10 most recently opened folders. Like the
   main app, choosing another sketch while one is open opens it in a new Lite
   window after Lite checks the folder. A sketch already open in another Lite
   window is marked. Open sketch, Resources and the board picker stay in front
   of their window until closed. Press Escape to close the top picker.
   The dialog's **Cloud** tab signs in to your MCU Flasher Cloud account (**Keep
   me signed in** lets the system keep the session for Lite and the main app) and
   lists your Cloud sketches. Choose one to download it into the main app's Cloud
   folder and open it; a copy without changes of its own takes the newest Cloud
   revision first, while an edited one opens as it is. **Save to Cloud** copies
   the open sketch to your Cloud as a new Cloud sketch: when the name is taken,
   **Replace** adds it as that sketch's newest revision and **Save a copy** keeps
   both. Create accounts, and push or pull Cloud sketches, in the main app.
   The dialog's **Shared Sketch** tab opens an ID that someone gave you: it shows the
   sketch first, and **Open shared sketch** saves your own copy in the main app's
   `SHARED` folder. Below it, choose one of your Cloud sketches to make an ID that
   works a number of times or always, and to copy or stop the IDs it has.
   **Secret Keys** opens below **Open sketch**. Enter your password if asked.
   The key list expands from the center of the workspace. **Add from Cloud** copies
   the keys you tick. If Local and Global Keys share a name, choose below the list
   which one the sketch uses.
2. **Board** searches the bundled official PlatformIO catalog by board name,
   ID, vendor, platform, MCU or framework. Multiple words match across these
   fields; exact names/IDs rank first, and misspellings offer labeled closest
   matches. Each build target is one row, showing its `platform / MCU / ID`, however
   many downloaded copies describe it. The **Recent boards** menu holds the last 5 selections. Select the exact
   board; Lite uses the main app's catalog default for its platform and framework,
   with no separate selector. Earlier Lite framework choices are ignored.
   Lite reopens with the board it was left with; another sketch's window starts
   without one, and no port is ever chosen automatically. A sketch opened in a
   window that already had one also starts with no board and no port; the monitor
   closes quietly and the board keeps running. Both histories persist
   in Lite's private settings.
3. **Arduino Compile and Upload prepare their tools automatically.** Main and Lite use
   one native package store, so prepared tools are used directly. Only missing
   requirements are downloaded once. The check
   includes optional uploaders such as `tool-avrdude`, as well as the selected
   platform, framework, compiler and SCons. No separate Prepare click is needed.
   **Resources > Boards** lists exact definitions in downloaded native platforms,
   including the main app's prepared store. Select a row to use that board.
   **Resources > Libraries** lists installed and downloaded libraries from both
   apps, Arduino's library folder and prepared frameworks. Select a library for
   all sample sketches, C/C++ files and headers, with the chosen file's code beside
   the list (below it in narrow or short windows). ZIP samples open without extraction.
   The native read-only viewer supports syntax colors, source selection,
   Copy code, Ctrl+F, case matching, Previous/Next and F3/Shift+F3. Escape leaves
   the find field before closing Resources. **Resources > Find more** searches the
   PlatformIO registry and installs the displayed version into the shared store.
4. **Compile**, **Upload** and **Clean** call the existing backend actions.
   Arduino Compile requires a sketch and configured board/framework. Upload
   additionally requires a selected, currently connected serial port. The worker
   checks readiness again before preparing tools and before dispatching.
   Lite reads saved source bytes again after tool preparation, before Compile
   or Upload checks the build. Saves made during the build or flash are picked
   up for the next action. The main backend handles incremental builds,
   source/output verification, complete upload images and restart checks.
   Clean affects Lite's build state and compiled-file
   cache, retaining packages, original sources, settings and recovery history.
   Each sketch retains separate exact-board/framework build workspaces. Upload
   automatically skips compilation when that board's saved source, configuration,
   dependencies and firmware bytes still verify. Switching back to a previously
   compiled board can reuse its own build. Changed or missing outputs and Clean
   require compilation again. There is no Skip Compile checkbox.
5. **Build monitor** shows action output. **Serial monitor** shows device output
   and holds the monitor's baud rate. **Connection** contains port selection, upload
   speed, Connect/Disconnect, sending and CR/LF controls. Lite looks for ports every
   second, so there is nothing to refresh, and the port list grows to show every one
   of them. Follow, Clear on action and Serial on success sit at the monitor's
   bottom-left, and **Terminal** at its bottom-right. Selecting a
   port does not open it; Connect uses the main app's passive serial connection.
   Baud changes request no reset. Upload retains the backend's monitor handoff.
   An ESP32 or ESP8266 board running ArduinoOTA is listed by its IP address with
   **(Wi-Fi)**: Upload sends to it over Wi-Fi, and Connect opens its sketch's
   command server on TCP port 5000 (`WiFiServer server(5000)`), with no baud rate.
   The Serial monitor shows the device's ANSI colors and styles (bold, dim,
   italic, underline, inverse; 16, 256 and 24-bit colors) in the theme's tones.
   Other escape sequences are hidden, a screen clear (`ESC[2J`, `ESC c`) empties
   the view, and Copy never includes the escapes.

### Code editor

The **Code editor** tab, or **View files** in the Sketch card, lists the sketch's
sources, notes and `data/` files and shows the chosen one with syntax colors, line
numbers, undo and **Find** (Ctrl+F). **Preview** beside Find shows a `.md` file as a page,
and **Edit** goes back to its text. A dot marks a file with unsaved changes.
**Save** (Ctrl+S) writes every changed file; Compile and Upload save first, and
closing Lite asks. When another program changed a file you are editing, Lite asks
which version to keep. **Show in folder** opens the sketch's folder. The editor opens
UTF-8 files up to 1 MB. Add, rename and delete files in the main app or your file manager.

### AI edits

An AI assistant that you run in Lite's terminal, such as Claude Code or Codex, changes the sketch's files itself.
While the terminal is open, each of its edits waits for you in a bar under the code: added lines are green,
changed ones blue (hover them to see the old text) and deleted ones red. **Accept** takes the change on screen and goes to
the next, from 1/3 to 2/3; the arrows step through them. **Reject** puts the rest of the file back as it was. New and
deleted files wait there, too. Compile, Upload and Save to Cloud wait until every edit is decided, and an undecided one
is still there after a restart. With the terminal closed, files that another program saves load without a question.

### Terminal

**Terminal** (Ctrl+`) shows or hides a shell in the sketch's folder under the monitor;
drag its top edge to resize it. Linux starts your own shell; Windows offers
PowerShell and CMD. **New** opens another terminal, and the list at the right switches
between them: **>** hides the list, **<** shows it, and the cross on a row ends that terminal.
Hiding the terminal keeps its programs running, **End session** stops the chosen one,
and closing Lite asks while a program runs in any. Ctrl+C copies a selection and otherwise
interrupts; Ctrl+V pastes (Ctrl+Shift+V on Linux). Ctrl+Shift+A selects everything, and a
click on an address opens it in the browser.

### MicroPython

Open a saved MicroPython sketch with a root `main.py`. The board picker then lists
MicroPython’s own boards, each with its firmware ID (ESP32 / WROOM is
`ESP32_GENERIC`), and Resources shows only MicroPython. **Compile** checks the
Python files with mpy-cross for the selected board. **Upload** sends them over the
115200-baud REPL to that board, already running MicroPython. With a Wi-Fi port
chosen, it sends them over WebREPL instead and asks for the board's WebREPL
password when neither the sketch's nor the saved one is accepted. **Clean**
clears the private copy's compiled files and rebuilds its sketch environment.
Lite prepares the sketch tools on the first action in its private copy of the
project.

If setup is required, choose **Resources → MicroPython → Install ESP-IDF**.
Lite shares the main application’s codebase-local SDK. Setup prepares each board’s
firmware in turn: the Build monitor shows the board, its firmware ID and progress
above that board’s full log. Resources has no Flash firmware action: **Upload**
writes MicroPython firmware first only when the board does not answer as a
MicroPython REPL, even after Lite restarts it the way esptool does.

The board picker follows the main app with equal-height, left-aligned rows and a
separate **Select Board** action. A search highlights its first regular result. Click a different row or
use Up/Down to move the highlight, then use Select Board, Enter, or double-click
to confirm. Choose a row explicitly when the picker offers closest matches.
Escape cancels. Long names truncate with the full target available on hover.
The results scroll inside the dialog and the search, count and confirmation
controls stay visible as you resize.

The header's **Light mode / Dark mode** button names the active theme and changes the complete interface,
including monitor colors and dialogs. Lite reopens as it was left: theme, window size
or maximized state, monitor tab, Follow, line ending, speeds and board. Light is used
until you choose Dark. Theme changes retain selections, logs and scroll positions. Status and USB port
details have separate bordered containers. The compact header and controls leave
the remaining height to the monitor; there are no promotional banners or footer.
Colors have one meaning each: yellow marks primary actions (Compile, Upload,
Open sketch, Connect) and the selected tab, coral marks Stop, Disconnect and
errors, and everything else uses the same paper surface and ink outline. Fields
and menus share one style and highlight on hover in both themes.

Native display scaling is applied once. Lite fits its initial window to the
current monitor, permits small windows down to 360×240 logical points, and
rechecks its fit when the monitor or scale changes. Narrow windows switch between
**Monitor** and **Sketch & Connection**; wider windows keep them side by side.
The controls have a reserved, visible scrollbar outside their cards. Short
monitor layouts and dialogs scroll to keep every control reachable, and long
names/diagnostics retain their complete text in tooltips and the Build monitor.

**About:** click the logo once, then pause: a card shows Lite's credits,
disclaimer and developer. It needs no Python, so it opens while Lite starts.

**Port status:** the mark beside **Serial port** is green when the selected
port's monitor is connected, yellow while it connects and red when it is not
connected; a Wi-Fi port shows a Wi-Fi mark, a USB port a dot. Hover it for the
state.

**Developer Access:** click the logo exactly five times, with less than 800 ms
between clicks, then pause. This opens the main application's existing ticket
portal in an owned helper window; another gesture brings that window forward.
The helper acknowledges a visible native window before activation; on Windows,
its GUI startup explicitly overrides the backend's hidden-console hook. Lite
permits only its owned helper to take focus while Lite owns the foreground.
Windows virtual-environment redirectors are resolved to their verified owned
GUI child, so readiness and focus use the actual portal PID.
Startup failures and slow startup appear in the Build monitor, and an accepted
portal close ends the standalone helper cleanly. Batched pointer releases and
layout retries preserve the exact five-click count. A gesture during Python
startup is retained until the helper can be started.
The normal account/local-key authentication remains required. Lite keeps local
portal data and saved credentials in its own namespace, while using the same
built-in cloud provider and account rules. The main workspace is not launched.
The ticket filters share a height and align with Search. The count tiles have
consistent insets within the ribbon. At laptop widths the filters share a row
below Search. Short portals scroll the dashboard and keep ticket contents readable.

Both monitors have Follow, Copy and display-only Clear controls, selectable
output, separate histories and a bounded 4,000-line view. Only visible log rows
are drawn. Fixed row heights, a fixed viewport and reserved scrollbars keep output
steady as long or partial lines arrive and when switching monitors. **Stop stays
visible** while idle or busy. It enables only for preparation you started, search,
compilation or upload connection, and its tooltip explains idle, starting,
stopping, cleanup and protected firmware-write/restart states. Closing Lite
is held while a command, compilation, download or firmware operation is active.
Lite's own start (reading the board list, tidying older tools) never offers Stop:
it ends by itself, and closing the window then ends it safely.
There is deliberately no assistant or Reset action.
Uploader and download progress updates replace their own activity row. Completed
warnings/errors remain in history, and decorative-mark removal preserves table
columns. A successful "Written and verified" upload remains a success report.

Preparation runs in a worker while the interface remains responsive. Stop during
preparation prevents the pending action from starting. A preparation failure
does not attempt or replay an upload. Once tools are ready, the original backend
receives the requested action exactly once and retains its flash-write guards.
Library searches have a 30-second elapsed budget and run in an owned cancellable
helper. Stop prevents late results and success messages. Windows jobs and Ubuntu
process groups retire only that operation's children, including redirector descendants.

## Isolation

Each worker refreshes a private byte-for-byte copy of the main Python source.
Build logic is reused, not independently rewritten. Lite never imports the main
workspace GUI or starts its editor/assistant services. Backend source updates
are picked up on the next Lite launch while no other Lite window is open.

Default writable state is separate from both the main app's settings and original
sketches, inside the MCU Flasher folder: `src/.user-data/linux/lite` on Ubuntu and
`src\.user-data\windows\lite` on Windows. Lite moves the state an earlier version
kept in `~/.local/share/mcu-flasher-lite` or `%LOCALAPPDATA%\mcu-flasher-lite` there.

That directory owns the backend snapshot, settings, staged sketches, caches and
`window.json`, the small file that remembers how the window was left.
Board packages and installed libraries use the shared store below. Only the Code
editor's Save and Reject on an AI edit write to an original sketch; protected original
cache/journal trees are not copied. The optional `MCU_LITE_STATE` override must be
absolute. Bootstrap sets `MCU_LITE_PYTHON` to the private environment it prepared, and `MCU_LITE_ROOT`
can explicitly locate this folder. No override is necessary for ordinary use.
Several Lite windows can share this state. Each window's worker registers
itself and keeps its scratch files separate; windows take turns installing tools
or libraries, and Developer Access opens in one Lite window at a time. A serial
port selected in the main app or another Lite window is shown as **in use** and
cannot be selected until that window releases it; the main app treats Lite's
selections the same way. Connect and Upload check this again before starting.
The first window to select a port keeps it, even if the board briefly
disconnects: Lite reselects its returning port (without connecting), and the
port is released only by choosing another port, choosing No port or closing.

For tool reuse, Lite finds the main app's native PlatformIO store before changing
its own environment: the main copy's `src/.platformio-mcu-gui` on Windows and
`src/.user-data/linux/platformio/<architecture>` on Ubuntu.
Both products read compatible packages directly from that one physical store.
Already prepared builds run concurrently. Installation and removal wait for
active package users, with coordination owned by the physical store rather than
one app's log folder. Missing packages are installed once; existing incompatible
versions are not silently adopted. Reuse needs no network access or file copy.

On upgrade, Lite consolidates its old private package store while no other Lite
worker or shared-store build is active. Unique packages move to the shared store;
different contents are retained side by side. A duplicate is deleted only after
its complete inventory and file bytes match the retained copy. Across drives,
migration verifies a staged copy before retiring the old one. Cleanup preserves
settings, staged projects, recovery history and unknown folders. It defers safely
when another window is using the packages. Each package's `Package files:` status
updates one line in the Build monitor. Cleanup runs off the command thread as part
of starting, and closing Lite ends it safely. A sketch supplied at launch, or the
board Lite was left with, waits for this work to finish.

Windows keeps any short-path junctions under its dedicated
`<drive>:\.mcu-flasher-lite\<state-hash>` namespace (or within Lite state when
drive-root creation is unavailable). It never repoints the main app's junctions,
cleans its legacy aliases or changes the user's global PlatformIO configuration.

Source capture is root-only, refuses linked sources, and is bounded to 128 files
and 8 MiB total. This version does not copy nested source/library trees or adopt
an original project's `platformio.ini`. Libraries belong in Resources. These
limits keep source ownership explicit and protect original application files.

## Build and verify

```sh
python3 LITE-MODE/tools/build.py
cargo check --locked --manifest-path LITE-MODE/Cargo.toml
cargo clippy --locked --all-targets --manifest-path LITE-MODE/Cargo.toml -- -D warnings
cargo test --locked --manifest-path LITE-MODE/Cargo.toml
.venv-linux/bin/python -B LITE-MODE/tools/verify.py
.venv-linux/bin/python -B LITE-MODE/tools/verify_preparation.py
.venv-linux/bin/python -B LITE-MODE/tools/verify_resources.py
.venv-linux/bin/python -B LITE-MODE/tools/verify_history_search.py
.venv-linux/bin/python -B LITE-MODE/tools/verify_upload.py
.venv-linux/bin/python -B LITE-MODE/tools/verify_developer.py
.venv-linux/bin/python -B direct/verify_lite_launch.py
```

On Windows, use `py -3 tools\build.py` from this folder and run `tools\verify.py`
with the private Python interpreter. Builds are standalone Cargo workspaces and
do not change the existing `desktop/` Rust migration.

For a portable Ubuntu binary with a glibc 2.39 floor, build using an Ubuntu 24.04
host or `cargo zigbuild --release --locked --target x86_64-unknown-linux-gnu.2.39`.
An ordinary build on a newer distro can require its newer glibc. The supplied
`UBUNTU` was linked with the 2.39 floor.

The hardware-free verifier mocks port enumeration and checks source capture,
backend action delegation, serial control behavior, settings isolation, Python
child startup and real Clean on disposable fixtures. An additional **opt-in**
compiler check downloads only into its own `temp/compile-proof` fixture:

```sh
.venv-linux/bin/python -B LITE-MODE/tools/qualify_compile.py --prepare
```

Alternatively, `--reuse-main` reuses compatible main-app packages in that owned
fixture. Automatic preparation also runs when no explicit `--prepare` is given.
The check builds a synthetic Uno sketch, repeats an unchanged build, changes the
source and verifies that framework objects are retained. It compiles a Nano into
a separate workspace, returns to each board and verifies automatic reuse. Source
edits, firmware corruption and Clean must reject reuse. It checks the optional
AVR uploader, constructs the real offline uploader recipe with serial opens
refused, and mocks the final device boundary to verify each Upload handoff. These are
tool/compiler checks; no physical upload is performed.

`./LITE-MODE/UBUNTU --preview` opens a visual preview without starting Python,
reading settings, enumerating ports or touching hardware. The capture options
`--capture PATH`, `--preview-size 700x560`, `--preview-serial` and
`--preview-resources` support isolated virtual-display layout checks.
`--preview-recents` adds explicitly synthetic history paths for previewing the
`--preview-projects` and `--preview-boards` dialogs.
`--preview-dark` captures the alternate palette without changing the remembered theme.
`--preview-sketch` displays synthetic files for checking the Sketch card.
`--preview-code` shows the Code editor (`--preview-page` its notes as a page, `--preview-review` with AI edits) and `--preview-terminal` the terminal.
`--preview-controls` selects the compact controls view and `--preview-error`
shows a synthetic long diagnostic. `--preview-resource-boards` opens board tools.
`tools/verify_layout.py` captures the actual
Rust renderer on an owned Xvfb display; its `--native` mode requires isolated
Windows Actions. It never starts Python tools, opens an account or touches devices.

## Platform evidence

Target scope is Ubuntu 24.04+, Linux Mint 22/23, Pop!_OS 24.04+ and Fedora 44+ (x64/ARM64), and Windows 10/11 x64, with
OpenGL 2.0 and the main backend's four-core resource floor. On a Windows whose graphics
driver has no OpenGL 2.0, Bootstrap lets Lite draw with the processor instead. Other
operating systems and Windows ARM64 are refused by the worker before setup.

Local evidence covers Ubuntu 26.04.1 x64, isolated X11/software-rendered GUI,
strict Rust linting, hardware-free integration and real incremental AVR builds.
The Windows executable is cross-compiled with its dedicated icon and GUI
subsystem; execution on native Windows remains pending. Native Ubuntu 24.04,
Ubuntu ARM64, Wayland interaction, physical USB upload/restart and serial driver
qualification remain pending. See [VERIFICATION.md](VERIFICATION.md).

## Bootstrap and releases

Lite is included in the public ZIP and Ubuntu per-user Bootstrap installation.
The shared ZIP supplies the Windows CP210x and CH34x USB drivers and the
WebView2 installer used by Bootstrap. Both USB drivers install from their INF
files with no window to click, and setup continues when Windows confirms each
driver.
Git checkouts copy tracked application files; public ZIPs carry a generated
`.mcu-flasher-sources.json`. New committed application folders/files enter both
without another folder-list edit. Private state, runtimes, caches and development
scratch stay outside that inventory; older ZIPs retain a reviewed fallback.
The main source updater already accepts new tracked application paths.


Windows verification: [Server 2025 CI](https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/actions/runs/43453179689)
passes Rust widget/input checks and real Developer Access processes at five
scales on Python 3.11/Qt 6.11 and Python 3.14/Qt 6.12. See VERIFICATION.md for
exact coverage; Windows 11, the native Rust renderer/driver and USB hardware
checks remain manual gates.
