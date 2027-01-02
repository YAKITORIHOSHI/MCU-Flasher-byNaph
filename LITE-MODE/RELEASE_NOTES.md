# MCU Lite — Release Notes

**Platforms:** Ubuntu 24.04+, Linux Mint 22/23, Pop!_OS 24.04+ and Fedora 44+ (x64, ARM64) · Windows 10/11 (x64)

MCU Lite is a lightweight native workbench for editing, compiling, uploading and
monitoring sketches. It ships inside MCU Flasher and
uses the same build tools, boards and libraries. To open and use it, see the
[Lite guide](README.md).

## What it does

- **Sketches.** Offers a system file chooser that shows sketch files (.ino,
  .py, C/C++, assembly (.S), .txt, Markdown or all files) and recent sketches on startup, with the last
  sketch ready to reopen. Lite validates a folder or source path before opening
  the sketch. Each sketch has its own workspace window. Lite refreshes the open sketch as you save
  changes in another editor. A tag above the sketch shows whether it is Standard Arduino,
  PLC (a root `.S` main and no `.ino`) or MicroPython. A sketch where two root files
  (`.ino`, `.c` or `.S`) each define a main does not open; Lite names them so you can
  delete all but one.
- **Code editor.** A tab beside the monitors lists the sketch's sources, notes and
  `data/` files and edits them with syntax colors, line numbers, undo, Find
  (Ctrl+F) and Save (Ctrl+S). Compile and Upload save changed files first, closing
  Lite asks about unsaved ones, and a file changed by another program is never
  overwritten without asking. **View files** in the Sketch card opens it.
  **Preview** beside Find shows a Markdown file as a page, with its tables, lists and
  colored code; **Edit** goes back to its text.
- **Accept or reject AI edits.** When an AI assistant in Lite's terminal changes the sketch, a bar under the code
  shows its changes one by one (1/3, 2/3) with **Accept** and **Reject**, as in the main app. Added lines are green,
  changed ones blue and deleted ones red. Compile, Upload and Save to Cloud wait until you decided.
- **Its own window frame.** Drag the header to move the window, double-click it to
  maximize, and resize the window at its edges. Minimize, Maximize and Close are at its right.
  A window left maximized fills the screen again at the next start.
- **Terminal.** The button at the monitor's bottom-right, or Ctrl+`, shows or hides
  a shell in the sketch's folder: your own shell on Linux, PowerShell or CMD on
  Windows, with colors, scrollback, copy, paste and links that open with a click. Several
  terminals run side by side in a list at the right, which **>** hides and **<** shows. They
  keep running while hidden, and closing Lite asks while a program runs in one.
  An `opencode` typed there starts at once, also after its background server ended.
- **Works without a graphics driver.** On a Windows without OpenGL 2.0, such as a virtual
  machine, Lite draws with the processor instead.
- **Cloud sketches.** The Open sketch dialog's Cloud tab signs in to your MCU
  Flasher Cloud account, or stays signed in when the main app or Lite kept the
  session, and lists your Cloud sketches. Choosing one downloads it into the main
  app's Cloud folder and opens it to compile and upload; a copy that has no
  changes of its own takes the newest Cloud revision first; a saved copy with
  changes of its own, or another sketch of the same name, opens as it is and is
  never replaced. **Save to Cloud**
  copies the open sketch to your Cloud, asking before it replaces a Cloud sketch
  of the same name. Downloading and Save to Cloud both carry the sketch's `src/`
  sources and `data/` Web Bundle files in their folders. Accounts are created, and Cloud sketches pushed and pulled, in the main app.
- **Secret Keys.** The button under Open sketch opens the main app's Local,
  Global and Cloud Keys in Lite's own style: a typed list (Type, Variable, Key)
  with each value hidden until **Show** at the row's end, and an entry row whose Save asks before it
  replaces a taken name and then puts the cursor back in Variable. With an
  account signed in, or a Secret Keys password on this computer, every opening
  asks for that password first, and **Keep my password** remembers it on this
  computer. The key list expands from the center of the workspace after unlock;
  if the keys cannot open, the window says so and offers **Try again**. Cloud Keys signs in through Open sketch's Cloud tab.
  **Add from Cloud** on Local and Global Keys opens its own window listing the vault's
  variables and copies the ticked ones. **Local / Global** below the list says which key
  the open sketch uses when both hold the same name; Clean never changes it.
- **Boards.** Searches the official PlatformIO board catalog by name, ID, vendor,
  platform, MCU or framework, ranks exact matches first and suggests close
  matches for typos. Each board is listed once, with its platform, MCU and ID.
  Selecting a board sets its platform and default framework
  using the main app's catalog, without a separate framework dropdown.
  A MicroPython sketch lists MicroPython's own boards instead, each with its
  firmware ID, such as ESP32 / WROOM with ESP32_GENERIC. The **Recent boards** menu
  holds the last 5; the full list shows no separate recent group.
- **Flavour.** The **Flavour** button in the header lists the selected board's
  Arduino IDE options for the open sketch, with **Restore to default**. Choices are
  the main app's: a CPU Frequency picked in the main window is already picked in
  Lite for the same sketch. Lite builds in the sketch's own build cache, so a
  build the main window made is uploaded without compiling again.
- **Compile, Upload and Clean.** Runs the main app's build and upload actions.
  Missing tools are prepared automatically before the first build. After tool
  preparation, Lite reads the latest saved source bytes. Upload reuses firmware
  when the saved build for that board still verifies against those bytes.
  On Ubuntu, ESP32 and ESP8266 boards upload over USB with the main app's own tools, as on
  Windows, instead of stopping with "requires MCU Flasher's private Python runtime".
  Clean works for MicroPython sketches too, clearing Lite's private copy's
  compiled files and rebuilding its sketch environment. As in the main app,
  builds pass the sketch's Secret Keys and bring in the libraries its libraries
  depend on, and Upload writes a sketch's `data/` folder, subfolders included, to
  an ESP board's LittleFS, over USB or Wi-Fi; a MicroPython board gets it in `/data`.
- **Monitors.** Separate Build and Serial monitors with Follow, Copy and Clear.
  Follow, Clear on action and Serial on success sit in one row at the monitor's
  bottom-left at every window size, wrapping only when the window is narrow; Clear
  and Copy stay beside the tabs. The serial port list refreshes by itself every
  second and grows when a port appears while it is open, instead of scrolling. A sketch opened in a window that already
  had one starts with no board and no port, as in the main app; the monitor closes
  without touching DTR or RTS, so the board keeps running.
  The Serial monitor shows a device's ANSI colors and styles in the theme's tones,
  hides other escape sequences, and clears its view when the device clears the
  screen; Copy never includes the escapes.
  With Serial on success checked, a successful upload or firmware flash opens the
  Serial monitor; a failed build stays on the Build monitor.
  Connecting never resets the board. The Serial monitor holds its baud rate; the
  Connection panel holds the port, upload speed and send controls. The baud menu
  is the Arduino IDE's (300 to 2000000) plus 1500000. ESP boards upload at
  115200 to 2000000, and 2000000 asks first because some adapters cannot keep
  up; other boards, such as the Arduino UNO, keep their own upload speed.
  MicroPython sketches have no upload speed: firmware always flashes at 460800,
  and neither does a Wi-Fi (OTA) port.
- **Wi-Fi (OTA) boards.** ESP32 and ESP8266 boards running ArduinoOTA join the
  port list by IP address, as in the main app, and Upload sends Arduino sketches
  to them over Wi-Fi, asking first when the sketch changes the board's Wi-Fi or
  OTA settings. A MicroPython board on Wi-Fi takes uploads through its WebREPL,
  and Lite asks for its WebREPL password when the board accepts no saved one. Connect then opens the sketch's command server on TCP port 5000:
  the Serial monitor shows what the board sends and Send writes commands to it.
- **Port status.** A mark beside **Serial port** shows the selected port's
  monitor: a Wi-Fi mark for an IP address, a dot for a USB port; green when
  connected, yellow while connecting, red when not connected. Hovering it names
  the state, so the monitor's port box shows only the port.
- **Logs on every port.** The Serial monitor's Logs list shows all of the
  sketch's logs or one at a time, beside the baud rate on USB and in its place
  on Wi-Fi: messages put between two copies of a log's tag, such as
  `<LOGS#Setup>Wi-Fi up<LOGS#Setup>`; a global log's (`<LOGS#!Status!>`) show
  in every log. A long log name shows whole on hover and in the list. Clicking
  Logs explains how.
- **Shared tools.** Lite and the main app use one package store, so boards and
  libraries prepared in either are available in both.
- **Resources.** Lists installed boards and libraries with their example
  sketches and source files, including those inside ZIPs, beside a read-only code
  viewer with syntax colors, copy and find. **Find more** searches and installs
  from the PlatformIO registry, by a library's name written any way or by a
  header it provides (`Adafruit_NeoPixel.h` finds Adafruit NeoPixel). For MicroPython sketches it holds only the ESP-IDF
  setup and 27 MicroPython samples beside their code: digital
  and analog read and write, buttons and interrupts, servos, imports, functions,
  classes, data types, timers, asyncio, deep sleep, UART, I2C, SPI, sensors,
  NeoPixels, touch, Wi-Fi, a web server, and files with JSON.
- **Safe ports.** A serial port selected in one Lite or MCU Flasher window is
  shown as in use and cannot be selected in another.
- **Stop.** Always visible; it cancels preparation, searches and other work you
  started that can be stopped safely, and explains when it cannot.
- **Remembered state.** Reopens in the theme, window size, monitor view, speeds and
  board it was left with. A port is never chosen automatically. Lite keeps its
  state inside the MCU Flasher folder, in `src/.user-data`.
- **Loading.** While Lite starts, a spinner says it is loading; the controls
  unlock when it is ready.
- **Interface.** Light and Dark themes, layouts that fit small, scaled and
  portrait screens, and a narrow view that switches between Monitor and
  Sketch & Connection. Board results and recent sketches scroll while their
  confirmation buttons stay visible. The setup window (Bootstrap) Lite opens
  wears the same paper look, in Lite's Light or Dark theme.
- **About.** One click on the Lite logo shows its credits, disclaimer and
  developer.
- **USB access on Linux.** When your account joined the `dialout` group after
  this desktop session started, Lite picks the group up as it opens, so USB
  ports open without signing out.
- **Developer Access.** Five clicks on the logo open the main app's private
  ticket portal with the same account sign-in, aligned filter fields and evenly
  inset ticket counts.

## What it contains

| Path | Contents |
| --- | --- |
| `UBUNTU`, `UBUNTU_ARM64`, `WINDOWS.exe` | Ready-to-run Ubuntu x64, Ubuntu ARM64 and Windows x64 executables |
| `run.sh`, `WINDOWS.cmd` | Build-and-launch fallbacks |
| `src/`, `Cargo.toml`, `Cargo.lock`, `build.rs` | The Rust interface source |
| `python/` | The background worker that runs builds, uploads and searches |
| `assets/` | Icons, interface images and MicroPython samples |
| `tools/` | Optional runtime setup, native build and verification scripts |

## Requirements

- MCU Flasher's first-launch setup (Bootstrap), which Lite runs automatically
  the first time it is opened. On Windows, the shared release ZIP supplies
  the CP210x and CH34x USB drivers and the WebView2 installer. Setup installs
  CH34x and CP210x from their bundled INF packages, with no installer window.
- Rust only to rebuild the executables, not to use them.

## Known limitations

- `UBUNTU_ARM64` is cross-built for glibc 2.39 and has not yet run on ARM hardware.
- Native Windows 11 and physical USB upload still need verification on real
  hardware. Wi-Fi uploads and the Wi-Fi monitor have been verified against
  simulated boards only.
