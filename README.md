# MCU Flasher

A desktop workspace for writing, compiling, flashing and monitoring
microcontroller firmware, with a code editor, serial monitor, terminals and an
optional AI assistant in one window.

![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Ubuntu%20%7C%20Mint%20%7C%20Fedora-blue)
![Toolchain](https://img.shields.io/badge/toolchain-PlatformIO%20%2B%20Arduino%20CLI-orange)
![License](https://img.shields.io/badge/license-MIT-green)

[Release notes](RELEASE_NOTES.md) (what it does and contains) ·
[Launcher guide](LAUNCHER/README.md) · [Ubuntu guide](direct/UBUNTU.md) ·
[Mint and Fedora](direct/OTHER_PLATFORMS.md) · [Lite](LITE-MODE/README.md) ·
[Simulator](SIMULATOR/README.md)

![MCU Flasher in action: OpenCode writes a blink sketch, its changes are accepted, then it is compiled, uploaded to an Arduino Uno and read in the Serial Monitor](docs/images/mcu-flasher.gif)

*MCU Flasher with a real Arduino Uno. The assistant's minute of work is sped up and shortened.*

---

## Supported systems

| System | Architectures | Launcher |
| --- | --- | --- |
| Windows 10 / 11 | AMD64 | `LAUNCHER/WINDOWS.exe` |
| Ubuntu 24.04 or newer | amd64, ARM64 (incl. Raspberry Pi 4/5) | `LAUNCHER/UBUNTU`, `LAUNCHER/UBUNTU_ARM64` |
| Linux Mint 22.x / 23.x | amd64 | `LAUNCHER/LINUX_MINT` |
| Pop!_OS 24.04 or newer | amd64 | `LAUNCHER/UBUNTU` |
| Fedora 44 or newer | x86_64, aarch64 | `LAUNCHER/FEDORA`, `LAUNCHER/FEDORA_ARM64` |

You need:

- A CPU with at least 4 cores (checked at startup).
- Free disk space for the default AVR / ESP32 / ESP8266 setup: about 10 GB;
  20 GB is recommended.
- An internet connection for the first setup.
- No system Python on Windows. Linux uses the distribution's own
  Python 3.10 or newer.

MCU Flasher runs on Windows and Linux only; macOS is not supported. Windows on
ARM is not supported. USB upload on Linux Mint and Fedora has not yet been
verified on physical hardware.

## Download

1. Download `MCU_Flasher.zip` from the
   [latest release](https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/latest).
2. Extract it and keep the folder together. Program Files is recommended on
   Windows; there, MCU Flasher asks once for permission
   to write to its own folder. Settings, caches and tools stay inside the
   folder, in `src/.user-data`; boards, libraries and Cloud sketches go to
   `Documents/_MCUFlasherByNaph_src`, or the folder you choose in the Download Manager.
3. Continue with [First launch](#first-launch).

On Android, open the latest release on the phone, download `MCU_Flasher.apk`
and open it. Allow your browser or file manager to install apps when Android
asks. The app needs an arm64 phone with Android 7.0 or later and USB host
(OTG) support.

The ZIP includes the private Windows Python runtime, MicroPython's release
archive, the CP210x and CH34x USB drivers and the WebView2 and Arduino CLI installers.

## Clone with Git

Install Git LFS before cloning so the checkout has the Windows component
installers and MicroPython's release archive that setup uses. [Git LFS](https://git-lfs.com)

```bash
git lfs install
git clone https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph.git
cd MCU-Flasher-byNaph
```

Run your system's launcher from the clone, for example `LAUNCHER\WINDOWS.exe`
on Windows or `./LAUNCHER/UBUNTU` on Ubuntu. On Windows, the clone already holds
the private Python runtime in `src\_python\` (Python's embeddable package). A clone is never updated automatically; run `git pull` to get the
latest version.

## First launch

1. Open the `LAUNCHER` folder and run the entry for your system (table above).
   On the very first start, a panel asks right away what MCU Flasher is for:
   **Standard Arduino**, **MicroPython** or **Both**. Only that part downloads. Add the other one later with **Settings → Standard Arduino setup →
   Install Standard Arduino tools** or **Settings → MicroPython setup → Install
   ESP-IDF**. Lite mode asks the same question. An installation that already
   has its tools is never asked. On a MicroPython-only installation, opening,
   creating or starting a Ghost Sketch in Standard Arduino first asks to download
   the Standard Arduino tools in Bootstrap, the same way a MicroPython sketch asks
   for ESP-IDF.
2. **Bootstrap** prepares a private Python runtime, the required packages and,
   for Standard Arduino, the board list and the tools of Arduino Uno, NodeMCU and
   every ESP32 board, plus the CP210x and CH34x USB drivers on Windows, in its own setup
   window. Linux may ask for your password to install system packages. Windows
   asks once for Administrator permission when it needs to install the bundled
   USB drivers. It installs CH34x from WCH's bundled INF and CP210x from the
   bundled Silicon Labs INF with its parameters, both with PnPUtil and no window
   to click, and continues once Windows confirms each driver (also when
   Windows 11 names the installed driver package only by its short name). This
   also works when the app runs from a network drive: the drivers and Windows'
   working folder stay on the local disk.
   Windows seeds pip when it creates the private Python environment.
   **Technical details** shows installer output. **Activity summary**
   shows the current setup phase and live PlatformIO package progress.
3. Choose or create a project, then select a board and serial port in the
   **Controls** bar. The first **Compile** for any other board adds that
   board's compiler and uploader once.

- **Ubuntu, Linux Mint and Fedora:** setup installs the application for your
  account in `~/.local/share/mcu-flasher/application` and adds **MCU Flasher**
  to All Apps (with **MCU Lite** on Ubuntu and Mint, and **MCU Simulator**). Start it from there afterwards.
  **Save credentials** and **Remember me** in Cloud need an unlocked desktop
  keyring; when it is locked, Cloud signs you in for that session only and says
  so. Uploading needs your account in the group that owns the USB serial port
  (`dialout` on Ubuntu, Mint, Pop!_OS and Fedora). When it is missing, setup asks once
  for your password to add it. MCU Flasher and MCU Lite pick the group up the next
  time they open, with no need to sign out. An older install asks inside the app
  the first time a USB port refuses it. Without it, an upload stops with
  "Permission denied" and the exact command to run.
- **Windows:** sign in to Cloud again after installing a fresh copy. Setup clears
  the saved Cloud sign-in for the current deployment on first launch, even with a
  prepared Python environment. For extracted copies, Bootstrap can verify an
  update through Git when the GitHub API is unavailable. MCU Flasher also starts
  from a mapped network drive or a `\\server\share` folder.

## Using MCU Flasher

![MCU Flasher with an AI assistant, uploading a blink sketch to an Arduino Uno](docs/images/mcu-flasher.webp)

| Task | How |
| --- | --- |
| Compile | **Compile** or Ctrl+R |
| Compile and upload | **Upload** or Ctrl+U (needs a board, and a port for serial uploads) |
| Upload over Wi-Fi (ESP32, ESP8266) | Upload once by USB with a sketch that starts ArduinoOTA (MicroPython: WebREPL), then pick the board's IP address in the port list |
| Save / Save All | Ctrl+S / Ctrl+Shift+S |
| Open or create a project | **Project** or Ctrl+O |
| Start a temporary sketch | **Ghost Sketch** in the project window; choose a folder when saving |
| Find in project | Ctrl+Shift+F |
| Go to definition | Ctrl+Click or F12 |
| Add, rename or delete files | The **+** chip after the last source tab, and the context menu on source tabs |
| Keep passwords and tokens out of the sketch | Open **SECRET KEY** beside the source tabs. When asked, enter your password to open the key list in place. Add a key (type, name, value) under **Local Keys**, **Global Keys** or **Cloud Keys** (requires sign-in), then use its name in the sketch (C/C++ macro, MicroPython `secret_keys`). If Local and Global Keys share a name, choose below the list which one the sketch uses. |
| Save the open sketch to your cloud, push it or pull it | **Cloud** in the title bar; **Project** → **Cloud** lists all your cloud sketches |
| Share a sketch with someone | **Share** in the **Cloud** window makes an ID that works a number of times or always. They enter it under **Shared Sketch**, beside **Ghost Sketch**, and get their own copy in the `SHARED` folder. Both of you need an MCU Flasher account |
| Add web files for the board | **+** → **Web Bundle** adds `data/`; Upload writes it to the board's LittleFS |
| Rename the sketch | **Rename sketch…** in a source tab's menu, or **Rename…** on the project window's Recent tab |
| Watch serial output | The **Serial Monitor** tab; the baud rate follows `Serial.begin()`, and **Logs** shows one `<LOGS#Name>` log at a time |
| See if the port is ready | The mark beside **Serial port**: green connected, yellow connecting, red unreachable; hover it for details |
| Talk to a Wi-Fi board | Pick its IP address: **Serial Monitor** shows what the sketch's `WiFiServer server(5000)` sends, and Send writes commands to it |
| Use an AI assistant | **Workbench → AI Assistant**, then choose an agent from the list; drop a file on it to type its path |
| Preview embedded sketch HTML | **Workbench → HTML Preview** for HTML in the current sketch's source files |
| Draw sketch wiring | Select a board in **Controls**, add a wiring comment to a pin, then open **Workbench → Schematic** |
| Take an AI edit back | **AI Changes** → **Revert edit** or **Revert session** |
| Boards, libraries and examples | **Resources** |
| Leave a library out of builds | **Resources → Installed**, select it, clear **Use in builds** |
| Recover a stuck board | **Settings** → **Soft Reset** or **Hard Reset** for the selected board |
| Change a board's options for one sketch (CPU speed, flash size, partitions, PSRAM) | **Flavour** in the title bar; **Flavour → Restore to default** undoes them |
| Credits and disclaimer | Click the **MCU Flasher** title once |

A Standard Arduino project needs one main sketch at its root: `<folder name>.ino`
that defines both `setup()` and `loop()`, or, for Arduino C, `<folder name>.c` that
defines `int main(void)`. **New** and **Ghost Sketch** offer four sketch types:
**Arduino C**, **Arduino C++**, **PLC** and **MicroPython**. A PLC sketch is the same
kind of project with an AVR assembly main, `<folder name>.S` (uppercase `.S`) that
holds `.global main` and a `main:` label, and it builds for AVR boards (Uno, Nano, Mega) only. If the project has one
clear main under a different name, the project selector offers to rename its folder
before opening it. A project with two mains (any two of a `.ino`, a `.c` and a `.S`)
opens with both names bold and red on their tabs, and Compile and Upload
wait until you delete one. Opening a sketch moves root helpers into `src/h`
(`.h`), `src/hpp` (`.hpp`), `src/cpp` (`.cpp`), `src/c` (`.c`) and `src/S`
(`.S`); Markdown notes (`.md`, added with the + chip) stay at the root and are
never compiled. A note's tab has **Preview** to read it formatted and **Edit** to go
back to its text. The tabs show only sketch files (`.ino`, `.h`, `.cpp`, `.c`, `.S`,
`.html`, `.css`, `.hpp`, `.js`, `.txt` and your `.md` notes); the `AGENTS.md` that
MCU Flasher writes for assistants stays out of them.

### MicroPython

Choose **MicroPython** in **Ghost Sketch** or **New**. When ESP-IDF is missing,
the project selector offers to download it before creating or opening a MicroPython sketch.
To open an existing MicroPython sketch, select the folder containing `main.py`. Keep additional
Python modules beside it. MCU Flasher creates a private `.venv` in each sketch
using `src/_python` on Windows and the application's native private Python on
Linux. The environment gets `mpy-cross` and `mpremote` on first use.
**Clean** refreshes the sketch: after asking, it rebuilds `.venv` with fresh tools
(this needs internet access) and removes Python caches (`__pycache__`). Every other
file stays, including AI assistant files and `.git`.

To import a standalone file such as `servo.py`, select it in **Project**, or open
it with MCU Flasher from your file manager, and confirm the move into
`servo/servo.py`. MCU Flasher creates the sketch’s `.venv` there and adds `main.py`
to start the imported file.

- **Board** lists MicroPython’s own boards, each beside its firmware ID:
  ESP32 / WROOM (`ESP32_GENERIC`), ESP32-S2, ESP32-S3, ESP32-C2, ESP32-C3,
  ESP32-C5, ESP32-C6, ESP32-H2 and ESP32-P4 (`ESP32_GENERIC_S2` and so on), and
  ESP8266 (`ESP8266_GENERIC`). Arduino boards, libraries and Resources belong
  to Standard Arduino sketches.
- **Compile** checks saved Python files with `mpy-cross` for the selected board.
  The Build Console shows file diagnostics and timings. Device-specific modules
  and peripherals still depend on the firmware running on the board.
  [Upstream MicroPython firmware catalog](https://micropython.org/download/)
- **Upload** copies the saved Python files to the selected board over its
  MicroPython serial REPL, then restarts the interpreter to run `main.py`.
  A sketch that keeps running, or a board still in `boot.py` waiting for Wi-Fi,
  gets Ctrl-C round after round; if it still does not stop, MCU Flasher restarts
  the board the way esptool does and stops it while it starts.
  A board that does not run MicroPython, such as one still running an Arduino
  sketch, first gets the selected board's MicroPython firmware (an ESP32-S3 with
  octal PSRAM gets the Octal-SPIRAM build). Select the board and serial port in **Controls**.
- **Upload over Wi-Fi**: upload once by USB with a `boot.py` that joins Wi-Fi and
  runs `webrepl.start(password="...")`. The board appears in the port list as
  **MicroPython board (Wi-Fi WebREPL)** without a cable: MCU Flasher and MCU Lite
  look for WebREPL on this computer's local network, and Serial Monitor's printed
  address or a board found before also count; pick it to
  upload and watch its output without a cable. MCU Flasher tries the saved
  password, then the sketch's, then its own, and asks for the WebREPL password
  only when the board accepts none of them. WebREPL serves one session at a
  time: close Serial Monitor on Wi-Fi or a browser tab on the board first, or
  press the board's Reset button.
- **Settings → MicroPython Firmware** builds or flashes the interpreter itself
  for the selected board. Flashing replaces the board’s firmware. The
  confirmation offers a separate option to erase existing flash data.
- **Settings → Hardware Reset Operations → Hard Reset (Erase Flash)** erases
  the board's flash and reinstalls MicroPython over USB. Upload your sketch
  again afterward.

To install or retry ESP-IDF from an open workspace, use
**Settings → MicroPython setup → Install ESP-IDF**. MCU Flasher saves a changed
sketch, installs the tools in Bootstrap, then reopens the workspace. The installation
unpacks MicroPython v1.29.0 from `installers/micropython-1.29.0.tar.xz` into
`src/micropython-1.29.0` (a copy without the archive downloads it first), downloads
ESP-IDF v5.5.2 once, then prepares every board’s firmware. Each ESP32-family board
downloads its ready-made firmware (about 2 MB, checked against its pinned SHA-256)
from the `micropython-v1.29.0-firmware` release instead of compiling for about ten
minutes; a board without one there, or whose download fails, is built locally. On
Windows, Bootstrap builds up to two such boards at a time and shows the current commands and pending
boards in **Activity summary**. **Technical details** and `setup.log` identify
the board for each line of output. ESP-IDF builds the ESP32 family. ESP8266 uses
MicroPython’s official image. Later starts use them offline; Bootstrap builds any
board whose firmware is missing or older than the source, so an upload never waits for it.
The SDK, downloads and SDK Python environment live in the application’s hidden
`src/micropython` on Windows or `src/.micropython` on Linux. On Windows,
setup can use short junctions to the SDK and its GCC toolchains when paths get
too long. Each Windows board gets its own temporary CMake project, and qstr
generation reads its compiler flags from files. Bootstrap and automatic firmware
preparation during Upload use the same build path. Setup prepares private Git
if it is missing.
A setup failure leaves Standard Arduino workspaces available. The SDK folder for
your host and ESP-IDF version contains the latest `setup.log`.
[MicroPython ESP32 build instructions](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/README.md)

The Assistant gets guidance for the opened sketch’s language, entry point,
board selection, build logs, and Serial Monitor. It reads live hardware choices
from the workspace or its read-only project state. It presses Clean, Compile and
Upload with the `mcu-flasher` command, so you watch them in the Build Console, and
when you ask it for a library it installs it with `mcu-flasher library "NAME"`
from the Arduino library index.

The window cannot be closed while firmware is being written, erased or
recovered, so a board is never left half-flashed. A serial port selected in one
window is shown as in use in the others.

**AI Assistant** keeps one themed loading card until the agent starts drawing
its interface. For a slow start, choose **Show startup output** on the card.
The Windows agent list shows progress while it downloads and verifies an assistant.

**HTML Preview** displays HTML from the current sketch, including unsaved edits
and Ghost Sketches. **Reload** reads the latest source before refreshing the page.
Choose **View**, enter the ESP32's local IP address and press Enter to open its
web page. Other HTTP or HTTPS addresses open in your default browser. Device IP
links in Serial Monitor fill in the View address.

**Schematic** opens when a board is selected in **Controls** and the sketch
has a wiring comment. Its guide shows comment examples and supported component
types for Standard Arduino and MicroPython. For ESP32 and ESP32-S3 Dev Modules, choose the pin count beside **Ground
sockets**. The 38- and 44-pin layouts use documented DevKitC headers. The 32-
and 36-pin layouts show logical GPIO directly on the board, with illustrative pad positions. **Save diagram**
writes the full PNG to **MCU Flasher Snapshots** in your Pictures folder. Each
terminal names its board pin. Hover a wire to trace it or use **Ctrl+wheel** to zoom. Check the full circuit before
wiring it.

Sketches can stay in writable SMB/network folders. Save, Save All and Auto-Save
replace complete source files even when the share does not support Unix
permissions. Failed saves keep the editor buffer available to retry.
Ghost Sketch can also save into a new or empty folder on a network share.
If terminal tabs or an Assistant session are running, **Save and Reset Sessions**
ends them before copying the sources. **Cancel** keeps the sketch and sessions
open. New terminal tabs open in the saved folder, and a visible Assistant that
was running starts a fresh session there. Replacing a project in the same window
or restarting that window also warns about sessions it will end.

**AI Assistant** shows the selected agent's live terminal startup, including
colors and any animation the agent draws. It starts the agent at the pane's
size and shares the Project Terminal's scrollback, clipboard shortcuts and
clickable links.
**Settings → AI Assistant → Assistant text size** sizes only the assistant's text,
in the running terminal too. **Auto Mode** accepts edits quietly and keeps them available to inspect
or revert in **AI Changes**. In Auto Mode the review bar stays hidden and edits
are not colored; the review button beside **+** at the top opens the bar when
you want it. Switch Auto Mode off to review pending conflicts or failed decisions.

![Reviewing an AI assistant's edit in MCU Flasher: each changed line marked, with Accept and Reject](docs/images/mcu-flasher-review.webp)

**Settings** covers the theme, interface size, editor behaviour, compiler
parallelism and serial options. To auto-save, enable **Auto-Save** and type a
delay from 500 to 10,000 ms. **Cloud Auto-Save** needs Auto-Save: once that has saved,
it pushes an open cloud sketch's changes in the background while the app is idle, at
most once per the seconds typed beside it (15 by default). The arrow beside the sketch name rises while a cloud
push is in progress. **Offline Mode**, for coding without internet, prepares
every default board's tools and MicroPython's firmware and sketch tools in advance,
then uses local packages only.

**MCU Lite** is a lightweight workbench for Linux and Windows. Open
`LITE-MODE/UBUNTU` or `LITE-MODE/WINDOWS.exe`. Use **Open sketch** to choose a
folder, then choose its exact board in **Connection**. Edit the sketch in Lite's
**Code editor** tab or in your own editor. Lite uses the
tools the main app prepared. See [Lite's guide](LITE-MODE/README.md).

![MCU Lite with the code editor and an AI assistant in its terminal](docs/images/mcu-lite.webp)

![MCU Lite in action: choosing a board, typing, then compiling](docs/images/mcu-lite.gif)

### MCU Simulator

**MCU Simulator** runs Arduino C++, plain C, MicroPython and micro:bit sketches on a
circuit you draw, without a board.
Open `SIMULATOR/WINDOWS.exe`, `SIMULATOR/UBUNTU`, `SIMULATOR/LINUX_MINT` or
`SIMULATOR/FEDORA` (AMD64 only). Its own setup installs what it needs. A circuit is a
project folder of its own, with a sketch for each board. Your sketches from the
main app open in it as copies, and a copy follows what you save. An AI assistant can
wire, code and test the circuit with you. See the
[Simulator's guide](SIMULATOR/README.md).

![MCU Simulator in action: the last wire is drawn on an Arduino Uno circuit, a button gets a trigger key, and the running sketch turns a servo and shows its angle on a display](docs/images/mcu-simulator.gif)

### Android app

![The Android app: first setup, a sketch in the editor, and the board list](docs/images/android.webp)

1. Sign in with your MCU Flasher account (Cloud sketches are shared with the
   desktop app), then create a sketch or open one from **Recent**, **Sketches**
   or **Cloud**.
2. Choose the board above the editor and tap **Compile**. The first ESP32 or
   ESP8266 build downloads its core.
3. Connect the board through an OTG adapter or a USB data cable, or choose an
   ESP board running ArduinoOTA under **Wi-Fi (OTA)**, and tap **Upload**.
   Upload compiles when needed, writes the firmware and shows the compile and
   upload log. MicroPython sketches upload over USB; the first upload installs
   MicroPython on the board.
4. **Sketch actions** add libraries (shared by every sketch), open the serial
   monitor once a board is attached by USB or found on Wi-Fi, and clean the
   saved build. See the
   [Android app's README](MCU_Flasher_APK/README.md) for details.

## Updates

Downloaded and installed copies check GitHub on launch and install a newer
version before opening, without asking.

- Updates wait until every MCU Flasher window is closed.
- Sketches, settings, build caches and private runtimes are never replaced, and
  a failed update keeps the current version.
- Updates are always on. Offline machines can set `MCU_FLASH_GUI_SKIP_UPDATES=1`
  to skip the check.
- An update refreshes the application files only. For a newer Windows runtime,
  download the latest release ZIP.

## Troubleshooting

| Problem | Action |
| --- | --- |
| The app does not start, or reports missing components | Close MCU Flasher and open it again: setup checks and repairs missing components, USB drivers included, on its own |
| Check readiness without changing anything | `./LAUNCHER/UBUNTU --check` (Linux) |
| Repair the Windows runtime | `direct\windows\run.vbs --repair` |
| Compile or upload errors | The **Build Console** tab and the per-sketch history in **Notifications** |
| Upload cannot connect to an ESP board | Hold **BOOT** while the upload connects, then release |

Launch logs are written to the `logs` folder of the installation.

## Development

```text
main/        PySide6 interface (main/qt) and core services (main/core)
src/         Runtime modules, offline editor assets, fonts and icons
direct/      Platform launchers, setup scripts and hardware-free verifiers
LAUNCHER/    Native launcher entries
LITE-MODE/   Lite mode launcher entries
SIMULATOR/   MCU Simulator, with its own setup, launchers and skills
MCU_Flasher_APK/  Android app (Kotlin, Jetpack Compose)
```

- From a clone, run the app with its private runtime:
  `.venv-linux/bin/python mcu_flash_gui.py` on Linux, or `LAUNCHER\WINDOWS.exe`
  on Windows.
- Run the hardware-free checks with `python direct/run_verifiers.py`.
- Contributor guidance lives in `.agents/skills/`. Work happens on `main`.
- Build the Android app from `MCU_Flasher_APK/` with `./gradlew :app:assembleRelease`
  (SDK, NDK and JDK versions in its README).
- Build release archives only with `direct/build_release.py`.
  Network checkouts are supported; ZIP permissions are verified independently
  of the share's support for host file modes.

## License

MIT. See [LICENSE](LICENSE).
