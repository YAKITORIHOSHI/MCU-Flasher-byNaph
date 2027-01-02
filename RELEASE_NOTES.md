# MCU Flasher — Release Notes

**Downloads:**
[`MCU_Flasher.zip`](https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/latest/download/MCU_Flasher.zip) (Desktop) ·
[`MCU_Flasher.apk`](https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/latest/download/MCU_Flasher.apk) (APK)

**Platforms:** Windows 10/11 (AMD64) · Ubuntu 24.04+ (amd64, ARM64) ·
Linux Mint 22.x/23.x (amd64) · Pop!_OS 24.04+ (amd64) · Fedora 44+ (x86_64, aarch64) ·
Android 7.0+ (arm64, USB host)

MCU Flasher is a desktop workspace for writing, compiling, flashing and
monitoring microcontroller firmware. A code editor, serial monitor, terminals
and an optional AI assistant share one window. The Android app edits,
compiles and uploads Arduino sketches from a phone. To download, clone and use
them, see the [README](README.md).

---

## What it does

- **Shared sketches.** **Share** in Cloud makes an ID for a cloud sketch:
  `mc-flshr-sktch-` and eight characters for a sketch, `mc-flshr-simul-` for a
  project of MCU Simulator. You choose how many times an ID works, or make it
  permanent, and you can stop it at any time. Someone else enters the ID under
  **Shared Sketch**, beside **Ghost Sketch**, sees what it opens and gets a copy of
  their own in the `SHARED` folder, next to `Cloud`. It is in MCU Flasher, MCU Lite,
  MCU Simulator and the Android app, and both people need an MCU Flasher account.
  The cloud itself counts the uses. An ID opens that one copy and nothing else of
  the account, and Secret Keys never go along.
- **Boards from a web address.** Boards of a package index that you add by its
  address are prepared like the built-in ones. Each chip in a package's menu, such
  as ATtiny25, 45 and 85, is a board of its own, and a board that PlatformIO lacks
  compiles with Arduino CLI and the package's own core.
- **A tidy Cloud folder.** Downloaded sketches are in `Cloud/MCU` and MCU Simulator's
  projects in `Cloud/SIMULATOR`. The first start after the update moves what was there
  before, each folder as a whole, and recent projects follow. A project that is open
  at that moment moves at a later start.
- **Its own windows.** MCU Flasher, MCU Lite and MCU Simulator draw their own title
  bars in their own look, for their windows and dialogs. Drag a bar to move the
  window, double-click it to maximize; snapping works as before.
- **AI assistants that update and uninstall.** An assistant that updates itself starts
  again by itself. **Uninstall** closes the assistant's own programs, removes
  everything it can and asks for administrator rights only when a step needs them.
  Hermes starts faster on Windows after its first start. Codex starts even when a leftover
  of its background server is in the way, also when you type `codex` in a terminal.
- **OpenCode starts quickly, and its picture holds.** In the AI Assistant of MCU Flasher
  and MCU Simulator, OpenCode no longer waits 5 seconds for a server that is gone, and a
  slow computer or a hidden workbench no longer ends its start. An `opencode` typed in a
  terminal, MCU Lite's too, starts at once as well. A click outside the assistant keeps
  its look, and frames, lines and logos are drawn without gaps.
- **Flavour: board options per sketch.** The **Flavour** menu in the title bar
  (it replaces View) lists the selected board's options as Arduino IDE's Tools
  menu has them, such as CPU Frequency, Core Debug Level, Flash Size, Partition
  Scheme, PSRAM, USB CDC On Boot, Erase All Flash and Upload Speed, in the same
  order. A sketch starts at the board's defaults, so a board used as it is builds
  as before. A choice is kept with the sketch in its build cache, applies to that
  sketch only and rebuilds it; changed options show in bold, and **Restore to
  default** puts them all back. An option PlatformIO cannot build, such as a
  custom partition table, is listed but greyed out. MCU Lite has the same Flavour
  menu and reads the same choices, and uses a build the main window made for the
  sketch instead of compiling it again. The toolbars (board selector, Compile,
  Upload) can no longer be hidden.
- **Build and flash.** Compiles and uploads with PlatformIO for AVR, ESP32,
  ESP8266 and other installed targets. Unchanged sketches reuse their last
  build, and every upload writes the complete firmware image set (on ESP32:
  bootloader, partition table and application). The console lists Libraries,
  Target Board, Compile Time, Actual Board and Upload Time, with one-line
  progress for flashing and repeat full builds. Actual Board shows what the
  connected board reports for every family: ESP chips their model, features,
  flash, crystal and MAC; AVR boards (Uno, Nano, Mega and others) their chip by
  signature, its flash, SRAM and EEPROM, and the bootloader version; any USB board
  its bridge or USB chip and serial number, with the board's clock and memory.
  ESP boards upload at 115200 to 2000000 (2000000 asks first, since some USB
  adapters cannot keep up); other boards, such as the Uno, keep their own speed.
  Compiles run up to two fewer compiler jobs than the PC's logical processors
  (10 on a 6-core, 12-thread PC, where they used to stop at 4) at lower priority,
  so the desktop stays responsive. An open port list grows when a board or Wi-Fi
  address appears instead of turning into a scrolling list. Opening another
  sketch starts it with no board and no port selected: the Serial Monitor closes
  quietly without touching DTR or RTS, so the board keeps running its sketch.
  A header that comes only with another board's core, such as `SoftwareSerial.h`
  on an ESP32, is named in the Build Console with what to use instead. Letting
  go of a log's scrollbar after a build leaves the view where you dropped it.
- **Wi-Fi (OTA) uploads.** ESP32 and ESP8266 boards running ArduinoOTA appear in
  the port list by IP address, with a Wi-Fi icon, found over mDNS on Windows
  and Linux. Upload sends the build over Wi-Fi with the OTA password from
  the system credential store, the sketch or a prompt, and first warns when the
  sketch changes the Wi-Fi network, its password or the OTA password, or drops
  ArduinoOTA. The project selector tags OTA sketches, saved or Ghost; any board
  can be chosen for an address, and HTML Preview's View opens its page (HTTP or
  HTTPS, asking before a self-signed certificate). Selecting an address opens its
  page in View right away, even for a sketch without HTML (Preview is then
  grayed out), and hides Upload speed, which a Wi-Fi upload does not use. With an
  address selected, Serial Monitor connects to the sketch's command server on TCP
  port 5000, shows what it sends, and Send writes commands to it. A Wi-Fi port
  has no baud rate, so only the Logs list shows there. A mark beside **Serial
  port** shows the selected port: a Wi-Fi mark for an address, a dot for a USB
  port; green when MCU Flasher reaches the board, blinking green while an
  upload, compile, clean or reload runs, yellow while connecting or
  reconnecting, blinking yellow when the board is reachable but its port is not
  (a Wi-Fi board that takes uploads but whose port 5000 does not answer or is
  not served; MCU Flasher keeps checking it every few seconds), blinking red
  while DTR/RTS resets the board, and red when it is disconnected, in deep
  colors that stand out on every theme. MCU Lite's mark uses the same colors. Hovering the mark or its caption
  shows the state on a card in the theme. Boards MCU Flasher already
  knows, and the selected one, are also asked at their own addresses on every
  pass, so a board that comes up later is found within seconds, even on networks
  that drop mDNS answers.
- **Serial Monitor.** Opening, reconnecting and closing never reset the board, and
  a board that is unplugged and plugged back in is picked up again.
  The baud menu is the Arduino IDE's (300 to 2000000) plus 1500000, and the rate follows the
  sketch's `Serial.begin()`, with timestamps, pause,
  copy and send. Beside it, over USB or Wi-Fi, the Logs list shows the messages a
  sketch puts between two copies of a log's tag, such as
  `<LOGS#Setup>Wi-Fi up<LOGS#Setup>`, together (**ALL**) or one log at a time; a global
  log's (`<LOGS#!Status!>`) show in every log, and clicking Logs explains how. A
  long log name scrolls in the field and shows whole in its tooltip and the list. Firmware can color its output with the full 16-color ANSI
  palette, text and backgrounds, normal and bright. After an upload the boot log
  appears from its first line, and runs of unreadable bytes are summarized. An
  ESP8266's own startup message, which the chip sends at 74880 baud at every
  reset, becomes one line that says so instead of bytes such as `\xe0\x00`
  (Main, MCU Lite and Android); choose 74880 to read it.
  With **Serial on Success** checked in the Build Console, a successful upload
  switches to the Serial Monitor; a failed build stays on the Build Console.
  With **Clear Serial Monitor on Action** checked, an upload clears the Serial
  Monitor again when it starts writing the board, so what the old firmware
  printed while the sketch compiled no longer stays above the new firmware's
  boot log (Main and MCU Lite). The box now starts checked on a new install;
  a choice already saved stays as it was.
  The monitors' options (**Clear Build Console on Action**, **Serial on
  Success** and the others) sit in one row at each monitor's bottom-left at
  every window size, full screen included, and wrap only when the window is
  narrow, centred in their strip on small screens; on a pane too short for every
  row (200% scaling on a 720p screen) the first row stays and the rest scroll,
  so the code editor keeps its lines. The connection state is the
  mark beside **Serial port**, not a label in the monitor. MCU Flasher's own log
  lines carry an SVG icon and no emoji; what the board prints keeps every
  character it sent. A status button at the Build Console's bottom-right says
  whether Compile and Upload are ready and, when not, why: no board or port, an
  action running, a Resources download or board preparation, or an open Resources
  window: Compile, Upload, Clean and Export wait until it closes. Pressing
  Resources while its window is open brings it to the front. While an action
  runs, the Resources, Project and Cloud buttons are locked, and so are MCU
  Lite's Open sketch, Recent sketches and its Cloud sign-in, until it ends.
  During Hard Reset, once the board connects, its boot connection bar ends as
  one line, `Connected — release BOOT`, in place of the `Hold BOOT` line.
  Public web links open in the default browser. MCU links open HTML Preview
  when the current sketch contains HTML.
- **Editor.** An offline Monaco editor with source tabs, bracket pairing,
  auto-save, Ctrl+Click / F12 into sketch and library headers and project-wide
  search. Code is checked by compiling: the Build Console shows each error with
  its file and line. HTML, CSS and JavaScript are colored as fully as C++ and
  Python, in every theme, and so are AVR assembly (`.S`), JSON and INI files;
  AVR registers and macros such as `PORTB` color as constants in C and C++. Save and Auto-Save support writable SMB/network
  folders whose permissions are managed by the share. With Auto-Save on, edits
  save themselves and Save and Save All are hidden; a Ghost Sketch keeps Save,
  which chooses its folder. The **+** chip sits after the last source tab and
  adds a file or a Web Bundle; once the sketch has its Web Bundle, it adds a file
  straight away. The red glass **SECRET KEY** button at the row's end opens
  Secret Keys. A tab opens as soon as it is pressed, so switching quickly between
  files no longer leaves the next tab unclickable for a moment. Source tabs can be
  dragged into a new order, and the + chip sits right after them; Web Bundle
  files sit after a divider, in a fixed order, and do not move. Each tab shows its
  file type's icon (.ino, C/C++ sources and headers, assembly, HTML, CSS, JavaScript, text,
  Markdown). Tabs show only sketch files: .ino, .h, .cpp, .c, .S, .html, .css,
  .hpp, .js, .txt and your own .md notes (.py too in a MicroPython sketch); the
  `AGENTS.md` MCU Flasher writes for assistants never takes a tab, and a Cloud
  upload leaves it out (each computer writes its own; an older cloud copy that
  holds one never replaces it). It is for the AI only: **Find all in project**,
  the Project selector's file list, Secret Keys and AI review never show it
  either. A Markdown
  tab's **Preview** shows the note formatted, as on GitHub, and **Edit** returns
  to its text; notes are never compiled. The + chip's **New file** window shows
  each file type as a tile (.ino, .c, .cpp, .S, .h, .hpp, .md, .txt) and where the
  new file goes, and the mouse wheel over the tabs slides them along their thin
  scrollbar.
- **Secret Keys.** Named values, such as Wi-Fi passwords and API tokens, that a
  sketch uses without writing them into its files: **Local Keys** for one sketch,
  **Global Keys** for every sketch on this computer, or **Cloud Keys** kept in
  the signed-in account, so every computer it signs in on can use them; each is
  sealed with AES-GCM. Cloud Keys is a vault that stores keys, like a wallet:
  builds use only Local and Global Keys, and **Add from Cloud** on the Local
  Keys and Global Keys tabs opens a window that lists the vault's variables
  (with a search for long lists) and copies the ticked ones, with their types. The
  button shows only while Cloud Keys is signed in and open. When Local and Global
  Keys hold the same name, the **Local / Global** choice below the list says which
  one the open sketch uses; each sketch keeps its own choice, and Clean never
  changes it. Local and Global
  Keys keep working when the account is signed out or cannot be reached, in
  MCU Flasher and MCU Lite alike. Each key is a **Type | Variable | Key** row, the key
  hidden until its eye shows it; the type list holds every Arduino C++ and
  MicroPython datatype, and a build writes the value as that type: C/C++ as
  macros, MicroPython as `secret_keys.py` sent with the program, only the keys
  its sources name. Saving a name that exists asks before replacing it. With an
  account signed in, every opening asks for its Secret Keys password (6 to 18
  characters, the same on every computer, made on first use). A compact window
  asks for the password and expands into the key list after unlock. The account
  password also opens it online and offers to change the Secret Keys password.
  With no account, Local and Global Keys open without a password, and only Cloud Keys shows a
  Sign in button; once the account is in, the sign-in window closes and Cloud
  Keys asks for the password before it shows.
- **Sketch layout and web files.** Opening or creating a sketch keeps its
  headers in `src/h`, C++ headers in `src/hpp`, C++ sources in `src/cpp`, C
  sources in `src/c` and assembly (`.S`) in `src/S`, with quoted includes
  updated. Markdown notes and the main sketch stay at the root.
- **Arduino C.** A Standard Arduino sketch's main can be a root `<folder name>.c`
  that defines `int main(void)` (plain AVR C, such as `avr/io.h` and
  `util/delay.h`), in place of the `.ino` with `setup()` and `loop()`. **New**
  and **Ghost Sketch** offer it as **Arduino C** beside **Arduino C++** (`.ino`)
  and write the matching empty or Blink template. A sketch where a root `.ino` and a root `.c`, or two
  root `.c` files, each define a main opens with a warning, shows both names
  bold and red on their tabs, and refuses Compile and Upload until one is
  deleted. The assistants' guidance for a `.c` main says: "Everything remains
  100% C, with no C++ dependencies."
- **PLC sketches.** **New** and **Ghost Sketch** offer four sketch types:
  Arduino C, Arduino C++, PLC and MicroPython (Ghost Sketch asks with four
  buttons). A PLC sketch's main is a root
  `<folder name>.S` in AVR assembly that holds `.global main` and a `main:`
  label, with an empty program or a Blink (PB5) template; helper `.S` files
  move to `src/S`. Compile and Upload build it for AVR boards (Uno, Nano,
  Mega) and say so when another board is selected. A root `.s` main asks to
  be renamed to `.S`, and a `.S` main beside a `.ino` or `.c` main is a
  duplicate like any other. Recent sketches and Cloud sketches tag it PLC.
  **Web Bundle** adds `data/index.html`, `style.css` and `app.js`: an animated
  Welcome to MCU Flasher page in the app's own glass, light or dark like the
  device that opens it, with the icon's chip and bolt at work and a Toggle LED
  button for the board. It loads nothing from the internet. On every
  computer, Upload writes an ESP32's firmware and `data/` (its LittleFS) in one
  write; an ESP8266 gets `data/` right after its firmware, and a MicroPython
  board gets it, subfolders included, in `/data` on its own filesystem
  (LittleFS on ESP32), each file read back to verify it, with the Build
  Console's LITTLEFS (data/) section as for Arduino. A Wi-Fi (OTA) upload sends `data/` to LittleFS first,
  then the firmware. Any files in `data/` go to LittleFS, web pages or not, and
  the Build Console calls them `data/`. `data/` is never created unless asked for.
- **Projects.** Local sketches, new-project templates, temporary Ghost Sketches
  and Cloud sketches with conflict-safe Push and Pull. The **Cloud** button in the
  title bar works on the open sketch: Push changes, Pull latest and Versions for a
  cloud sketch, **Upload local** for a local one, which then offers to download the
  cloud copy and work on it. **Project → Cloud** lists every cloud sketch. Recent and Cloud lists tag
  each sketch Standard Arduino or MicroPython, and a cloud mark sets a Cloud sketch
  apart from a local copy of the same name. The Cloud list, its history and Push
  show the date and time of each update instead of a version number, and when
  the code was last edited (sketches saved before this was recorded show it after
  their next edit); **Cloud Auto-Save** in Settings, available
  while Auto-Save is on, pushes an open cloud sketch's changes in the background
  once Auto-Save has saved them and the app is idle, at most once
  per the seconds typed beside it (5 to 3600, 15 by default). The toolbar cloud
  arrow rises while Auto-Save pushes the sketch. Opening a Cloud sketch that is
  already saved on this computer with different changes asks first and opens the
  saved copy unless you choose the cloud version; a hidden sketch ID tells whether
  the two still match. Push, Pull and Cloud Auto-Save carry the sketch's `src/`
  folder (`.c`, `.cpp`, `.h`, `.hpp`, `.S` and other sources, in their subfolders), its
  root Markdown notes and its `data/` Web Bundle files too, and Pull puts them back in the same folders. Cloud sign-in offers Forgot password,
  and the account menu changes the password. Every Cloud password field has an eye
  button that shows or hides what was typed, and a sign-in that fails keeps the
  email and password as typed. When the system keyring is locked or does not
  answer, a correct password still signs in for that session, saves nothing and
  says so, where it used to wait and then refuse. On Linux, setup offers once to
  add your account to the serial-port group (`dialout`) through the system's
  administrator prompt, and an upload refused with "Permission denied" now names
  that group and the command to fix it. A copy installed before that offer asks
  inside the app the first time a USB port refuses it. MCU Flasher and MCU Lite
  pick the group up as they open, even when the desktop session started before
  your account joined, so the port opens without signing out. A touchpad pinch no longer scales the
  editor's tabs and **+** button; Ctrl + and Ctrl - change the editor's text size,
  and Ctrl+wheel does nothing there. Each project can open in
  its own window. **Rename sketch…** in a source tab's menu, **Rename…** on the
  Recent tab and Rename on the Cloud tab rename a sketch's folder and its main
  `.ino` together (a MicroPython sketch keeps `main.py`), and its cloud copy with
  them (an Arduino C sketch's main `.c` likewise); an open sketch reopens under the new name. A Ghost Sketch asks to be saved on close only when its text
  changed. Ghost Sketch saves support new and empty network folders,
  preserving the temporary original and refusing occupied destinations.
  Saving with live terminal or Assistant sessions asks first, waits for them to
  stop, and opens new sessions in the saved folder after the editor confirms it.
- **MicroPython.** Ghost Sketch and New offer Standard Arduino or MicroPython.
  MicroPython sketches need ESP-IDF (about 6 GB), which downloads once, only
  when you choose MicroPython on the first start or ask for it later, inside
  the Bootstrap window, and stays in the app folder; later
  starts use it offline. If the app moved (Program Files to Documents, a shared
  folder to the PC) or an update replaced its Python, setup points ESP-IDF's
  Python environment at the app's current Python, keeping its packages, and
  creates any work folder that is missing, instead of stopping at "No module
  named 'encodings'". MicroPython v1.29.0 comes with the app as its official
  release archive, which setup unpacks once. An unchanged Ghost Sketch closes without a save
  question before ESP-IDF installs. Each sketch keeps
  its own `.venv` beside `main.py`. The board picker lists MicroPython’s boards
  with their firmware IDs: ESP32 / WROOM (`ESP32_GENERIC`), ESP32-S2, S3, C2, C3,
  C5, C6, H2, P4 and ESP8266. Compile checks the sketch with `mpy-cross` for that
  board, Upload copies it over the MicroPython REPL with a progress bar, and the
  Build Console shows what the board reports (MicroPython version, CPU, flash,
  RAM, filesystem and MAC) and, after the upload, its RAM and Flash use. A board
  without MicroPython gets the firmware Bootstrap prepared first, and an ESP32-S3 with octal PSRAM (R8, R16V) gets the
  Octal-SPIRAM build its eFuses call for. The Build Console names that step
  FLASHING MICROPYTHON FIRMWARE, writes bootloader, partitions and firmware in
  address order, and then shows RESUMING UPLOAD for the sketch. MicroPython sizes its filesystem from the
  flash at every start. A board whose `boot.py` joins Wi-Fi and starts WebREPL
  appears in the port list as **MicroPython board (Wi-Fi WebREPL)** without a
  cable: MCU Flasher and MCU Lite find WebREPL on the local network, so a board
  uploaded from either app shows up in the other. Upload and Serial Monitor then work over Wi-Fi, with
  its WebREPL password kept in the credential store. Upload tries the saved, the
  sketch's and the app's WebREPL password in turn and asks only when the board
  takes none, and it names a board that is busy with another WebREPL session.
  Uploads over USB and Wi-Fi wait for a board that answers slowly and skip what
  a running sketch prints, so they finish where they used to stop with "could
  not enter raw repl". Over USB, Upload interrupts a running sketch round after
  round and, if it still does not stop, restarts the board as esptool does and
  stops it while `boot.py` starts, instead of rewriting MicroPython's firmware.
  That restart, and the one after writing firmware, also reach a board on
  Windows' built-in USB serial driver, which sends an RTS change only together
  with DTR. A board whose filesystem MicroPython cannot read ("The filesystem
  appears to be corrupted", after firmware was written over other data) gets a
  new, empty one before the upload, as on MicroPython's first start.
  **Settings → Hard Reset (Erase Flash)** erases a
  MicroPython board and reinstalls its firmware over USB. Open With opens any `.py`
  file as a sketch. Right after installing
  ESP-IDF, setup prepares each board’s firmware. On Windows, up to two boards
  build at a time in separate temporary CMake projects. Bootstrap shows current
  and pending boards and labels technical output by board. ESP8266 uses
  MicroPython’s official image. Later starts prepare missing or outdated firmware.
  On Windows, ESP-IDF scripts use isolated Python with their own module
  directories and UTF-8 output. Short toolchain junctions work around GCC's
  Windows path limit. qstr generation reads arguments from files in both setup
  and upload-time firmware builds.
  Skip Compile and Upload speed are hidden for these sketches; firmware always
  flashes at 460800. Clean refreshes the sketch: it
  rebuilds `.venv` with fresh tools and removes Python caches, keeping every
  other file.
- **Workbench.** AI Assistant, HTML Preview, and Schematic share the
  collapsible right panel. HTML Preview renders embedded pages from the current
  sketch's source files and unsaved edits. Preview blocks device requests.
  Live connects to the selected MCU web server, opens a board address clicked in
  Serial Monitor (an address the board prints enables the tab), and keeps the page loaded and refreshing while you switch to
  Preview or another workbench tab. Workbench reuses analysis of
  unchanged source files, and Reload reads the latest HTML before rendering.
- **Schematic.** Select a board and configure GPIO to generate a 2D
  wiring diagram from the sketch. Pin comments identify components and series
  resistors. Parts stand on both sides of the board, or in one column when the
  panel is narrow. Each signal wire has its own color, every terminal names the
  board pin it goes to, and the wires are ordered to cross as little as possible. Choose another ground socket for any component,
  hover to trace a wire, and save a PNG to MCU Flasher Snapshots in Pictures. Documented board layouts
  include the 38-pin ESP32-DevKitC V4 and the 32-pin ESP32-C6-DevKitC-1.
  Standard Arduino and MicroPython draw the same board for the same chip (ESP32S3 Dev
  Module and MicroPython's ESP32_GENERIC_S3, for example), and on ESP32-S3 boards
  a NeoPixel on IO48 is the board's own
  SMD RGB LED, drawn lit on the board with no separate part or wires.
  The diagram browser opens on demand and is released when you leave Schematic.
  Workbench dialogs fit the current monitor and display scaling.
- **Terminals and AI assistant.** PowerShell and CMD on Windows, Bash on Linux,
  and the coding assistant you choose: OpenCode (built in), Claude, Codex,
  Antigravity or Hermes, downloaded only when you ask for it. One click on a tool
  starts it. A file dropped on a terminal or the Assistant types its quoted path;
  the assistants follow a switch between light and dark while they work. Agent rows highlight on hover. Right-click offers to uninstall a
  downloaded agent, keeping its settings and sign-ins. On OpenCode it offers Repair: OpenCode's settings
  and auth.json are copied to `~/opencode-backup-<date>`, OpenCode is closed, uninstalled from every
  channel (winget, npm, Scoop and Chocolatey on Windows; npm, Homebrew and its installer on Linux), its
  data is wiped, and it is installed again with `winget install -e --id SST.opencode` or opencode.ai's
  installer. Steps that need an administrator are listed for you, never run. The list shows only while the computer is online and
  returns by itself when it reconnects; its ⓘ opens a disclaimer stating that each
  tool belongs to its own maker, not to MCU Flasher. The Assistant starts the
  selected CLI at the pane's size behind one themed card and reveals its live
  colors and animation on the first interactive frame. It shares the Project
  Terminal's scrollback, clipboard shortcuts, links and Ctrl+= / Ctrl+- zoom
  (Ctrl+0 resets). Resizing a terminal or the Assistant refits it once the size
  settles, without flicker. Codex runs with `--yolo`, so it acts without asking you
  first, and also with `--no-daemon` for a sketch on a network share or after a failed start, and shows a `--no-daemon` badge. Both run VS Code's
  terminal engine (xterm.js 6.1, drawn with WebGL on a graphics card) and
  paint each redraw whole, so animations such as Claude Code's stay smooth. On
  Linux,
  Hermes and the tools it brings (about 3 GB) stay inside the app's `.ai-agents`
  folder. Each assistant gets Standard Arduino or MicroPython guidance for the sketch's
  entry point, selected target, build results, Serial Monitor and its log names,
  Wi-Fi uploads and monitoring, web pages for HTML Preview and the wiring
  comments Schematic draws. The Windows agent list shows installer progress.
  Hermes uses its own Python dependencies and its launcher is checked before the
  download is marked complete. OpenCode uses the installed CLI command.
  Settings sizes the assistant's text live. Its file edits are
  highlighted for you to accept or reject in light colors that keep the code's
  own syntax colors readable: added lines green, changed lines blue, and removed
  lines shown in red where they were, with their original text, between the
  lines around them. A changed line no longer has a red underline; its
  original text is in its hover. The counts use the same green, blue and red.
  With several changes in a file, Accept takes
  the one shown (1/3, then 2/3, then 3/3) and Reject drops the rest. Where you
  have unsaved text in the same file, Accept takes the AI's code and Reject keeps
  yours; no save and no Compile puts your text over the AI's before you decide.
  Undo AI belongs to the sketch it was made in. The edits can also be
  accepted as they arrive with Settings → AI
  Assistant → Auto Mode, also when several arrive at once. In Auto Mode the
  review bar stays hidden and edits are not colored on every desktop OS; the
  review button beside + opens the bar on request. AI Changes retains the edits,
  including pending conflicts and failed decisions. The assistant may read what
  the Build Console and Serial Monitor show, and it presses **Clean**,
  **Compile** and **Upload** with the `mcu-flasher` command instead of building
  in its terminal: the action runs in MCU Flasher, where you watch it, the Build
  Console says the AI pressed it, and the assistant reads the outcome. When you
  ask the assistant for a library, it installs it with `mcu-flasher library`
  from the Arduino library index, where every Compile finds it, and a
  notification says what was installed; a header name such as
  `Adafruit_NeoPixel.h` finds its library even when forks ship the same header.
  The assistant reads and changes the sketch's **Flavour** with
  `mcu-flasher flavour` (for example `mcu-flasher flavour PSRAM=opi`), when you
  ask for it or a fix needs it; a notification says what it changed, and
  **Flavour > Restore to default** undoes it. MCU Lite uses the same choices.
  One AI works on a
  sketch at a time: an assistant given a task while another works on the sketch,
  in the Assistant or a terminal, says so and waits; the subagents an assistant
  starts count as that assistant. AI Changes gives each assistant session
  its own section, groups its edits by prompt and names the assistant that made
  them, and an edit, a prompt or a whole session can be reverted later. Beside its status, one button returns to the list and
  **Restart** opens a fresh session. `/exit` ends the session and returns to the list too.
  On a light theme at 100% display scaling, OpenCode and the Project Terminal
  draw with the sharper text renderer, so thin letters stay readable on
  lower-resolution screens. CMD and OpenCode also start when MCU Flasher runs
  from a NAS, a Raspberry Pi share or any other network folder: their temporary
  folder stays on the PC's own disk. The mouse wheel over the tool tabs no longer
  switches between Terminal and Assistant. When the window stops responding for
  two seconds or more, MCU Flasher writes what it was waiting on to
  `gui-stall-<process id>.log` beside its crash logs.
  Windows starts the embedded tools with hidden consoles and shows Assistant
  startup errors in the pane. CMD and the Assistant share one temporary UNC
  mapping per share in the workspace. The last session releases it, and builds
  read from the share into their local workspace.
- **Notifications and devices.** Both are cards with a short line and details on
  request.
- **Boards and libraries.** Browse, download and prepare board packages and
  Arduino libraries, and read their example sketches. Each board is listed once.
  **Update All** on the Installed tab updates every package that has an update,
  one after another. The Installed tab also lists the libraries each board core
  brings, such as ArduinoOTA, WiFi and Servo, which cannot be deleted there, and
  **Use in builds** turns any library off so Compile and Upload leave it out.
  Each installed library and board shows a short hash ID (the same release has
  the same ID on every computer; search finds it), and a library added by hand,
  such as a GitHub copy, that the Arduino library index does not list is
  labelled **External**. Search finds a library by its name written any way
  (`Adafruit_NeoPixel` finds Adafruit NeoPixel) or by a header it provides
  (`Adafruit_NeoPixel.h`). While a board or library downloads, extracts or
  prepares, its notification card fills a ▰ bar with the share done.
  When a sketch's library is in more than one folder, the Build Console names
  the copy it uses; the board core's own copy comes first. Resources is hidden for MicroPython sketches, which do not
  use it. While a compile or upload runs, Resources downloads and deletes
  nothing; Compile and Upload wait only while a Resources download, update or
  delete runs. A library a sketch uses
  brings the libraries it depends on (Adafruit SSD1306 brings Adafruit GFX Library
  and Adafruit BusIO): Compile and Upload use a copy already prepared and download
  a missing one once, from the Arduino library index into the Libs folder.
  Offline Mode, for coding where there is no internet, prepares every default
  board's tools and, for MicroPython, ESP-IDF, every board's firmware and the
  sketch tools in advance, then uses local packages only.
- **Board recovery.** Soft and Hard Reset reflash a board to a known state,
  clearing lockups, boot loops and frozen sketches.
- **Safe hardware use.** A serial port belongs to the window that selected it;
  other MCU Flasher and Lite windows show it as in use. A window cannot close
  while firmware is being written, erased or recovered.
- **Setup and repair.** The first launch prepares a private Python runtime, the
  required packages, the board list and the boards' tools: every ESP32 board in
  the board list (342 Arduino ESP32 boards), plus Arduino Uno and NodeMCU, so
  none of them waits for a download on its first compile. Every other board's
  compiler and uploader are added once, on its first compile. The tools arrive
  as MCU Flasher's own board packs (Windows and Intel/AMD Linux): about 600 MB,
  unpacked while they download (about 6 GB on disk), because PlatformIO's
  registry limits how much one network, such as a school's, may download. A
  stopped download continues where it was. Bootstrap also installs the CP210x and CH34x USB drivers on
  Windows, in its own setup window. MCU Flasher, MCU Lite and MCU Simulator are
  added to the Windows Start menu, with their icons even when the app runs from
  a network share, and to All Apps on Ubuntu, Linux Mint and Fedora. Bootstrap runs
  whenever one of them starts, so it has no entry of its own. On Linux, each
  downloaded package is committed to disk with one flush instead of one per
  file, which took minutes per ESP32 package on a laptop hard disk. Bootstrap stages the
  CH34x driver from WCH's bundled INF with PnPUtil, with no window to click, and
  waits until Windows verifies the driver, which Windows 11 reports by the
  driver package's short name. WCH's own setup window is no longer used. Driver
  setup keeps its files and Windows' working folder on the local disk, so it
  also works when the app runs from a network drive. CP210x setup stages Silicon Labs' universal INF and applies its
  parameters. The **Activity summary** shows the current Node.js and OpenCode
  stage, with OpenCode's check and download under one heading.
  **Technical details** shows installer output.
  Windows Bootstrap installs WebView2 from its bundled installer when it is
  missing, never through winget, and verifies its registration. It installs
  Arduino CLI for this account without an Administrator prompt, from Arduino's
  own checked download, or from the bundled installer when that download fails.
  Arduino CLI and the OpenCode assistant never keep the app closed: when one
  cannot be installed, MCU Flasher opens with a warning and the next start tries
  again. Downloads on Windows also trust the bundled certificate list, so
  GitHub, PyPI and Espressif downloads work on PCs whose Windows holds only a
  few root certificates; this is what stopped ESP-IDF and MicroPython setup
  there.
  When Bootstrap must first download its window components (a fresh copy, or a
  recreated `env`), a small window names the step and the time so far instead of
  showing nothing. Bootstrap and the "What will you use MCU Flasher for?" panel
  show MCU Flasher's own taskbar icon, also when the app runs from a network
  drive, and the panel uses the glass style over a blurred background. It finishes its package cleanup before
  opening the workspace. Windows uses a verified virtualenv with a pip seed for
  embeddable Python and keeps PlatformIO's package progress in live rows.
  Every Python environment on Windows, ESP-IDF's included, now holds real copies
  of its files. On a network drive the links virtualenv made arrived as empty
  files, so ESP-IDF's Python could not start (code 3221227285) and setup looped
  on "Retry ESP-IDF Setup"; a copy left broken that way is rebuilt. When MCU
  Flasher runs from a network drive, ESP-IDF and its compilers install on the
  PC's own disk, in `%LOCALAPPDATA%\MCU-Flasher\micropython`, because Windows
  cannot give the compilers a short path to a network folder.
  MicroPython setup no longer compiles every board: each ESP32-family board's
  firmware comes ready-made from the `micropython-v1.29.0-firmware` release, one
  small archive per board checked against its pinned SHA-256, so the setup that
  took about two hours on Windows now spends most of its time downloading ESP-IDF.
  A board whose download fails is built on the PC as before. The boards'
  firmware now downloads four at a time instead of one after another, so this
  step finishes several times sooner on a normal connection.
  The ESP32-P4's MicroPython firmware builds again, on Windows and Linux. Setup
  left out ESP-IDF's version setting, so the P4's Wi-Fi component chose no
  co-processor and the build stopped at "Unknown Slave Target".
  A board that is still built on the PC uses all the CPU cores its SDK disk
  allows. Running the app from a network drive no longer limits these builds
  to one compiler at a time, so a Windows board takes minutes, not ten or more.
  Flashing MicroPython onto a board shows the same Flashing bars as any other
  upload (bootloader, partition table, firmware) instead of esptool's long list
  of "Writing at" lines.
  A fresh Windows setup no longer fails every Python package at once: esptool is
  published only as source code, so setup now installs the build tool it needs
  (setuptools) first.
  MicroPython setup on Windows no longer stops at "No module named
  'python_version_checker'": ESP-IDF's own Python can now run ESP-IDF's
  scripts directly, which its version check does.
  The small window shown while Qt downloads says what it is waiting for and
  shows the download as a progress bar.
  When Windows still holds the old Python runtime folder, for example right
  after it changed on a network drive, the launcher retries for a few seconds
  and then asks you to close MCU Flasher and start it again, instead of saying
  the runtime is missing.
  The code editor opens again when MCU Flasher runs from a network drive on
  Windows. Its browser engine could not start there and showed "Editor renderer
  stopped (exit 18). Reloading…" over and over; the app now keeps a copy of
  that engine on the PC's own disk, in `%LOCALAPPDATA%\MCU-Flasher\webengine`,
  and runs it from there with its security sandbox still on.
  Standard Arduino sketches compile again when MCU Flasher runs from a mapped
  network drive on Windows. The build stopped at "Arduino.h: No such file or
  directory" because the board tools were reached by the share's `\\server`
  name, which the compiler cannot open; builds now use the drive letter.
  A MicroPython upload shows "Connecting to the MicroPython REPL…" and then
  "Connected to the MicroPython REPL" in the same line, not as two lines; Wi-Fi
  uploads do the same for the board's WebREPL.
  A USB MicroPython upload whose board stops taking a file partway (on Windows,
  "COM3 did not accept more of the command in time" on the first upload after
  the app starts) opens the REPL again and writes that file once more, as a
  second click did; a second stall is reported.
  A Wi-Fi upload (OTA or WebREPL) no longer fails on the first try when the
  Serial Monitor was still connecting to the board: the upload now waits until
  that connection has closed, so the board is free when the upload starts.
  Preparing a MicroPython sketch's tools no longer lists pip's lines with the
  folders they come from on your PC; the Build Console shows one line naming the
  tools it installed.
  On Windows, the "i" beside Project, which explains where to keep the MCU
  Flasher folder, now shows at every window width while the folder is outside
  Program Files. It used to disappear with the sketch path when the window was
  narrow.
  An installation set up for MicroPython only now asks before it opens or
  creates an Standard Arduino sketch: "Download Standard Arduino tools" saves your work,
  installs the boards, toolchains and PlatformIO in Bootstrap, then
  reopens MCU Flasher. Before, the sketch opened with no boards to pick from.
  On Ubuntu, Linux Mint and Fedora, the Bootstrap window now keeps up with setup
  and looks like Windows Bootstrap: board, tool and Python package downloads move one
  live progress bar, packages already installed are counted in one line, and each
  step appears as it happens instead of minutes later. The run log in `logs/` still
  keeps every line. While several board packages download at once, the setup
  window counts the finished archives and the megabytes received, so it keeps
  moving on Windows and Linux instead of standing at one percentage.
  Bootstrap no longer installs Servo, ESP32Servo and ArduinoJson by default. A
  sketch that includes them can still add them from Resources; ArduinoOTA
  comes with the ESP32 and ESP8266 cores. The libraries for ST7789 displays, such as
  the GMT130-V1.0, are installed with the boards.
  The first launch of a fresh Windows copy clears the saved Cloud sign-in even
  if a private Python environment has already been prepared.
  Any other board's compiler and uploader
  download the first time you compile for it. Node.js LTS can come from winget;
  every other Windows component comes from its bundled installer or checked
  archive, and a normal start asks for no permission. Every start of MCU Flasher
  and MCU Lite opens the Bootstrap window, which checks for an application update,
  then runs and logs every installation check before opening the workspace; on
  Windows, a window opened while the workspace already runs opens directly. When MCU Flasher,
  MCU Lite or MCU Simulator is missing from the folder, any of the three
  downloads it again and leaves every file you already have alone. The setup
  windows have round corners and no title bar; drag one by any empty part.
  Windows Bootstrap can
  verify a newer branch revision through Git when the GitHub API is unavailable.
  Updates come straight from the GitHub repository with Git and, after the
  first, download only the files that changed. A Windows copy without Git
  downloads the official, checksum-checked Git for Windows (MinGit, about 40 MB)
  once into the app folder, beside the one MicroPython setup uses; Ubuntu,
  Linux Mint and Fedora install Git with Bootstrap's other system tools. Until
  Git is ready, an update uses GitHub's source archive instead. Windows
  Bootstrap now gets Git for Windows as one of its own checks, and when
  GitHub's API does not answer (its hourly limit, for example) it gets Git
  first and checks the repository through it, so a copy without Git no longer
  misses an update. Ubuntu, Linux Mint and Fedora check through Git the same way.
  An application update shows its stage, percentage and elapsed time on the
  status line, with no progress bar.
  The first start asks right away, in a floating panel, whether
  MCU Flasher is for Standard Arduino, MicroPython or both, on Windows and Linux and
  in Lite mode. Only the chosen part downloads; Settings adds the other one
  later. Windows also starts from a mapped network drive or a \\server\share
  folder.
  A repair launch
  rebuilds anything missing. Windows restores a missing or damaged Qt runtime
  first, with no console window, and the workspace offers that repair when it
  finds Qt broken. A missing Arduino CLI, or one that does not run, is replaced
  with a working one at the next start. Every start also downloads again a
  deleted default board folder (Arduino AVR, ESP32), the default boards' tools,
  and ArduinoOTA if the ESP32 or ESP8266 core lost it; offline, the workspace
  still opens and the next start tries again. If setup is ended part-way (for example from Task
  Manager), the next start stops what it left running, returns the boards and tools
  to the last safe point and continues, resuming partial downloads; a failed board
  step is retried once the same way. Every start also restores files missing from
  the private Windows Python (a debloated Windows can remove some, such as
  `html.entities`) from the bundled runtime. OpenCode installs through npm on every
  system, falling back to the pinned release; when OpenCode refuses its session
  database ("Database is not empty and has no session table"), Bootstrap and the
  AI panel set it aside as `opencode.db.unusable-<date>` and OpenCode starts with
  a fresh one. A working OpenCode is never updated or reinstalled.
- **Memory and CPU.** Builds run as many compilers at once as the computer's
  cores and memory allow, counting about 0.7 GB for each, so a PC with many
  cores and modest memory is not pushed into swapping. The search for
  WebREPL boards on the local network runs at most once a minute, 32 checks at
  a time; boards found before are still checked on every pass.
- **Everything in one folder.** Settings, caches, board tools, accounts and
  Lite's state stay inside the app folder, in `src/.user-data`, with a separate
  set for each system, so one folder can serve Windows and Linux. Data that
  earlier versions kept elsewhere moves in at the next start, and its old
  folders are removed. Downloaded boards, libraries and Cloud sketches stay
  yours: they live in `Documents/_MCUFlasherByNaph_src`, or the folder chosen
  in the Download Manager, which is created again whenever it is missing. On Windows, an ⓘ beside the sketch
  name recommends keeping the folder in Program Files and disappears once it is there. In Program Files,
  Windows asks once for permission to write to the folder.
- **Interface.** Liquid Glass in each theme's own material: white frost held by a
  steel edge in Frosted Light (the default), smoked blue glass in Glass Dark and teal
  sea glass in Solarized Dark, with caught light along the top of every sheet and
  button and the theme's accent along the bottom. Sheets and cards cast a soft
  shadow below them, never a dark outline. The AI review bar and the editor
  follow the same glass, as do the project selector with its Cloud sketches and
  Settings, and the assistant
  list shows each tool's own icon. Tooltips are the theme's glass too, and hovering
  an action shows its shortcut as key caps, whatever its state: Compile Ctrl+R,
  Upload Ctrl+U, Save Ctrl+S, Save All Ctrl+Shift+S, Project Ctrl+O, the search's
  F3 / Shift+F3, and the Terminal tab's zoom keys. Also an
  automatic interface size, and layouts that fit monitors from 800×600 to 8K,
  including half-screen tiling. At 1366×768 and 1024×768 the Controls keep
  their captions above their fields, and the title bar drops optional captions
  before any action. On Linux at any Interface size, lists, menus and tooltips
  open at their field and every change reaches the screen whole. The title shows
  a spinner until the editor and board list finish loading, and one click on it
  shows the credits, disclaimer and developer.
- **MCU Lite.** A separate lightweight workbench for Linux and Windows
  that shares the prepared tools, boards and libraries with the main app. Its
  **Code editor** tab edits the sketch's files with syntax colors, undo and Find,
  and a **Terminal** button opens shells in the sketch's folder under the monitor.
  Open sketches refresh after external saves. Upload checks the latest saved
  source bytes after tool preparation before reusing a build.
  Sketch and board pickers keep their confirmation actions visible on small
  windows. Choosing a board configures its platform and framework automatically.
  Sample code opens beside its list, and Lite reopens as it was left. The setup
  window Lite opens wears Lite's own paper look. Lite shows that it is loading
  until its controls respond, tags the open sketch Standard Arduino or MicroPython,
  and offers MicroPython samples, from digital and analog read and write to
  classes, Wi-Fi and a web server. Lite builds a sketch's `src/h`, `src/cpp`
  and `data/` folders with it, and uses the main app's Secret Keys: Local Keys
  travel with the sketch, Global and Cloud Keys come from the main app.
  Compile and Upload bring the Build monitor to the front, and web addresses,
  IP addresses and `.local` names in the Serial monitor are links that open in
  the default browser. Its own
  **Secret Keys** window, under Open sketch, edits all three behind the same
  password, and a save puts the cursor back in Variable.
- **Developer Access.** Private issue tickets shared across your signed-in
  devices, with aligned search and filter fields and evenly spaced count tiles.
- **MCU Simulator.** Runs Arduino sketches on a drawn circuit, without a
  board: an Arduino Uno with a built-in processor emulator, and ESP32, ESP32-S3 and
  ESP32-C3 boards in Espressif's emulator. LEDs, diodes, capacitors, transformers, buttons,
  servos, sensors, displays, logic chips, breadboards and DC and AC supplies follow Ohm's law, so a
  part over its limits heats up and breaks until **Reset**. Diodes, transistors, op-amps, coils
  and motors have the curves of their datasheets, compared with SPICE, and a circuit without any
  board runs too. A button or a switch can have a key of the
  keyboard, such as Q, which presses it while the circuit runs. Texts, pasted pictures and drawings
  explain a circuit on its map. A running circuit has a processor
  core of its own, so drawing and moving the map does not slow it down. Wires and parts follow
  the pointer in a circuit with hundreds of them too, and the project saves itself every ten
  seconds, also while the AI works on it. The Inspector and a multimeter
  show volts, amperes and watts. ESP32 boards have WiFi, with a router that leads to the
  internet (web servers, HTTPS, Firebase), and Bluetooth Low Energy. **Print** saves the
  circuit, its schematic and the list of components as a PDF. Several boards, two of the same
  kind included, run together and can talk over their TX and RX pins, at the baud rate that
  each sketch sets. A project
  is a folder with the circuit and one sketch project for each board, opened with the main
  app's project window and code editor, and only what changed is compiled. A sketch of
  the main app opens as a copy in a project, and the copy follows what you save there.
  The **AI** tab has the main app's assistants: they place and wire parts, edit the sketches,
  compile, run, arrange the schematic, and read the Serial Monitor, the Inspector and
  pictures of the circuit.
  Secret Keys work in both. Its own setup window installs updates and what it needs. Windows 10/11,
  Ubuntu, Linux Mint and Fedora, AMD64 only.
- **Android app.** Edits Arduino and MicroPython sketches. It compiles Arduino
  ones on the phone for
  ESP32 boards (ESP32, C2, C3, C5, C6, H2, P4, S2, S3), ESP8266 NodeMCU and
  Arduino AVR boards, then uploads them over a USB OTG adapter or data cable,
  or over Wi-Fi to ESP boards running ArduinoOTA, found over mDNS or by IP
  address. ESP boards enter the bootloader through DTR/RTS. The Upload panel
  shows the compile and upload log and names a crash or boot loop after the
  write; the Serial monitor reads and sends over USB or Wi-Fi (TCP port 5000).
  Libraries are shared by every sketch and install without choosing a board;
  each sketch keeps its compiled firmware until it changes, and Clean removes
  it. The screen stays on while the app works. Cloud sketches are shared with
  the desktop app, and the AI assistant uses NVIDIA NIM with your own key.
  Every AI conversation has an ID such as `mc-flshr-AI-7K2QX9B4M1ZT8WRA`: naming
  it in another conversation continues it there. A message takes up to 10 files,
  together under 50 MB (code, logs, PDFs and pictures), and pasted images.
  New Sketch offers Arduino C (`.c`), Arduino C++ (`.ino`), PLC (`.S`, AVR
  boards) and MicroPython (`main.py`, ESP32 and ESP8266 boards). A MicroPython
  sketch uploads over USB: a board without MicroPython gets its firmware first,
  then the sketch's files, each checked on the board. The Serial monitor's **Send**
  and **Ctrl+C** work with the running program and the `>>>` prompt. Sketches use the desktop's `src/`
  and `data/` layout; Markdown and `.S` files can be added from the file tabs,
  and two main files in one sketch are shown in bold red and not compiled. Tabs
  show sketch files with a file-type mark (never `AGENTS.md`), a Markdown tab has
  Preview and Edit, and the editor colors C, C++ (with AVR registers), AVR
  assembly, HTML, CSS, JavaScript and Markdown. The AI chat can be scrolled while
  a reply streams, long replies continue by themselves, and asking for a library
  installs it from the Arduino Library Manager.
  The Serial monitor shows ANSI colors and tinted log levels, opens web
  addresses and IP addresses in the default browser, and sends again after
  the automatic switch from an upload. Compiles, Wi-Fi uploads and AI replies
  keep running in the background and notify when they finish or fail.
  **Flavour** in the editor's menu lists the board's Arduino IDE options for the
  open sketch (CPU Frequency, Core Debug Level, Flash Size, Partition Scheme,
  PSRAM, USB options, Upload Speed and others), kept with the sketch, starting at
  the board's defaults, with **Restore to default**.

## What the downloads contain

`MCU_Flasher.zip` holds the desktop app:

| Path | Contents |
| --- | --- |
| `LAUNCHER/` | One launcher per system: `WINDOWS.exe`, `UBUNTU`, `UBUNTU_ARM64`, `LINUX_MINT`, `FEDORA` and `FEDORA_ARM64` |
| `mcu_flash_gui.py`, `main/`, `src/` | The application, its offline editor, fonts, icons and themes |
| `src/_python/`, `src/python-runtime/` | The private Windows Python runtime (Python's embeddable package) with its packages, and the copy that restores it, so Windows needs no system Python |
| `installers/` | Windows CP210x (with Silicon Labs' universal driver) and CH34x USB drivers, the Microsoft WebView2 installer and MicroPython's official release, which ESP-IDF setup unpacks into `src/micropython-1.29.0/` |
| `LITE-MODE/` | MCU Lite for Ubuntu and Windows |
| `soft_reset/` | Recovery sketches for ESP32, ESP8266, AVR, STM32, RP2040, SAMD, nRF52, Renesas and Teensy boards |
| `index_json/` | Board package catalogs |
| `direct/` | Platform setup, launch and repair scripts, and hardware-free checks |
| `cleaner/`, `DANGER-ZONE/` | Maintenance tools: cache and dependency cleanup, runtime reset and crash diagnostics |

The archive holds project files at its root, without a wrapper folder. It
contains no sketches, settings, accounts or build caches.

`MCU_Flasher.apk` is the Android app. It carries the arm64 compilers and the
Arduino AVR core; the ESP32 and ESP8266 cores download on first use.
Release archives can be built from network checkouts while retaining native
launcher permissions inside the ZIP.

## Requirements

- At least 4 CPU cores.
- Free space for the default AVR / ESP32 / ESP8266 setup: about 10 GB; 20 GB
  recommended.
- Internet access for the first setup.
- Android: an arm64 phone with Android 7.0 or later and USB host (OTG)
  support, and a USB data cable or OTG adapter for the board.

## Known limitations

- Windows on ARM is not supported.
- The Android app runs on arm64 phones only.
- Claude, Codex and Antigravity, and Hermes on Windows, install where their
  makers' installers put them, outside the app folder.
- USB upload on Linux Mint and Fedora has not yet been verified on
  physical hardware.
- Wi-Fi (OTA and WebREPL) upload and Serial Monitor over Wi-Fi, on the desktop and Android,
  have been verified against simulated boards, not yet physical ones. The board connects back to the
  computer, so the firewall must allow MCU Flasher's Python on private networks.
- macOS is not supported: MCU Flasher runs on Windows and Linux only.
- Keyboard handoff on native Windows 11 has so far been verified only on hosted
  Windows test runners, not yet on a Windows 11 PC.
