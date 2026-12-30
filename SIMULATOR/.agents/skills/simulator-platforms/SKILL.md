---
name: simulator-platforms
description: Running MCU Simulator on Windows and Linux. Covers the launchers, the Python runtime, private tools, first-time preparation, stored files, settings through environment variables and the code shared with MCU Flasher. Read before changing launchers, paths, downloads or anything that depends on the system.
---

# Platforms

The app supports AMD64 computers with Windows 10 and 11, Ubuntu, Linux Mint and Fedora. A change must work on all of them. If you could test only one, say which one in your report.

## Starting

People open `WINDOWS.exe`, `UBUNTU`, `LINUX_MINT` or `FEDORA`. The Linux ones only start `run.sh`. Their sources are in `launcher/`, and `launcher/build.sh` builds them.

Every start goes through setup, `bootstrap.py`. Its docstring lists **every** dependency of the simulator and where each one comes from. When you add an import, a program or a file that a fresh computer does not have, add it there in the same change, and try it on a system that has nothing installed.

1. First, `bootstrap.py::prepare_libraries` checks Linux system libraries (the list is `../direct/ubuntu/preflight.py`, which holds what the window needs under X11 and under Wayland, on every processor) and `bootstrap.py::prepare_packages` checks Qt and the other packages. On Windows, `launcher/windows.cs` uses MCU Flasher's complete Python when it can run locally. Otherwise it copies the bundled Python to the Simulator's private folder. On Linux, `run.sh` starts setup with the system's own Python and the window runs in MCU Flasher's private environment when there is one. A Python that a person installed is never used. Setup uses MCU Flasher's Qt when it is complete. `WHEELS` must hold what the shared code in `../main` imports too (pyserial, cryptography): a Simulator without MCU Flasher's packages has only these, and `PROBE` imports each of them. Setup turns off Windows' own message boxes about damaged programs (`SetErrorMode`), so a broken tool is repaired without a question.
2. `bootstrap.py::update_application` checks for and installs updates before preparing the tools. `bootstrap_window.py::SetupWindow` shows the update on its own copper trace. The first start may have to get Qt to open this window. In `--setup` mode the update goes first and progress appears in the terminal.
3. `bootstrap.py::STEPS` prepares the fast processors, the emulators, Arduino CLI, the compilers for the Uno, the ATtiny and the micro:bit, the optional ESP32 compiler and the menu entries of all three programs. Each trace is its step's progress bar. Then `main.py` starts, with `MCU_SIM_SITE` telling it where Qt is.

- Updates use `../src/modules/app_update.py`, including its policy, lock and rollback. One update covers the whole MCU Flasher folder. A Git checkout, an open workspace from this installation, or an unavailable check leaves the installed files in place. A copy without the shared updater skips the step silently.
- `bootstrap.py::check_folder` downloads MCU Flasher's own files again when they are gone, before anything else runs. `bootstrap.py::restore_programs` starts the download of a missing program in the background. Both add absent files only. `launcher/windows.cs` does the first job when even the bundled Python is missing.
- On Windows, MCU Flasher's own Python runs a hook at its start (`../src/modules/win_subprocess_hide.py`) that puts MCU Flasher's folders on the import path before the first line of the Simulator. `bootstrap.py` and `main.py` therefore put their folders in order at every start, also when a folder is on the path already: `main` is MCU Flasher's package and `bootstrap` is the Simulator's. A Simulator that skipped folders it found there could not open its setup window for anyone who had opened MCU Flasher first. `selftest/test_bootstrap.py` starts both files with and without the hook.
- Updates are installed from the setup window, so a release whose window cannot open would never get the next one. `bootstrap.py::repair` then looks for the update without the window, starts again, or says what is wrong.
- `bootstrap.py::restart_after_update` returns to the launcher once with the original arguments. On Windows the setup window waits for the launcher to exit before the update can replace it. Closing the window lets a replacement that has started finish safely.
- A tool step checks what is there, by running it where that is possible, and repairs a damaged tool.
- A step prepares everything in a temporary folder and `bootstrap.py::publish` swaps it in, so a closed window never leaves half a tool.
- Tool archives setup downloads directly have a pinned version and a SHA-256. This includes the libraries Servo and Keypad, and ATTinyCore, which goes beside Arduino's own AVR core and needs no index. The micro:bit's core goes there too. Of its compiler, `bootstrap.py::ARM_UNUSED` leaves out what a Cortex-M0 never needs, which saves 300 MB, and it is unpacked in folders with short names, because a path on Windows has at most 260 characters. A failed download of these two or of Keypad only leaves a note, because everything else works without them. Board cores use the indexes bundled in `../index_json/`, so they can install without downloading a newly signed index.
- `bootstrap.py::admit` refuses ARM and unsupported systems with a plain sentence. The Linux systems are MCU Flasher's own list.
- Errors that a person can act on are `bootstrap.py::SetupError`. The whole story is in `setup.log` beside the tools.

Some things are built by us and shipped in `prebuilt/`, because a person's computer cannot build them:

| File | Made by | Make it again after a change to |
| --- | --- | --- |
| The fast Uno and micro:bit processors, for each Python version | `build_avr.py` | `sim/avr/core.py`, `sim/arm/core.py` or their .pxd files |
| The fast circuit solver, for each Python version | `build_avr.py` | `sim/solver/core.py` or its .pxd file |
| The ESP32 emulators for Windows and Linux | `build-qemu.sh` on Ubuntu 24.04 | `esp32-gpio.patch` or the QEMU release |
| The micro:bit's own runtime and its MicroPython, `microbit.zip` | `build-microbit.sh` on Linux | `microbit_dal/` or a release of either |
| MicroPython for the ESP32 chips, `micropython.zip` | `build-micropython.sh` on Linux | `esp32_link/`, `micropython/` or a release of MicroPython |

The app reads the MicroPython firmware from these files as it needs it, so there is no setup step for them. Setup unpacks only the micro:bit's runtime, `bootstrap.py::prepare_microbit`, because its compiler has to see it.

`selftest/test_bootstrap.py` fails when a fast processor or solver does not match the source.

## Files for each system

- One folder can be used by a Windows VM and its Linux host at the same time. `sim/host.py::runs_here` therefore looks inside a program before using it, and `sim/host.py::TAG` keeps the tools apart. Find tools through `sim/host.py::private_tool`, never by a fixed path.
- `sim/host.py::PRIVATE_RUNTIME` holds prepared tools. `sim/host.py::build_cache` holds finished builds, and deleting it is safe. `sim/host.py::ESP_RUNTIME` holds the ESP32 compiler. Keep that path short on Windows, where the compiler cannot open a path over 260 characters.
- The choice of light or dark is kept by `gui/theme.py::remember_theme`, as "light" or "default", and the Charge flow choice and the state of the graphics card are in the same `gui/theme.py::saved_settings`. A selftest that changes either gives QSettings a folder of its own.

## Settings

| Variable | Use |
| --- | --- |
| MCU_SIM_ARDUINO_CLI | A certain Arduino CLI |
| MCU_SIM_BUILD_CACHE | Moves the stored builds, and an empty value turns them off |
| MCU_SIM_BUILD_JOBS | Parallel jobs when `build-qemu.sh` builds the emulators |
| MCU_SIM_CORE | `window` runs the circuit in the window's own program, to look for a mistake or to compare |
| MCU_SIM_EDITOR | `plain` keeps the simple text field instead of Monaco, which saves memory |
| MCU_SIM_QEMU_XTENSA, MCU_SIM_QEMU_RISCV32 | A certain ESP32 emulator |
| MCU_SIM_SITE | The folder with Qt, set by setup |
| MCU_FLASH_GUI_SKIP_UPDATES or MCU_FLASHER_DISABLE_APP_UPDATE | Set either to `1` to skip automatic app updates |

## Shared with MCU Flasher

Many files in `gui/` import from `../main` for the icons, menus, dialogs, wiring drawing area, project window, Resources and taskbar helpers. The sketch editor loads Monaco from `../src/editor/bundle.js`. Those files belong to the other app. Use them as they are. If one must change, ask the owner, because it changes that app too. `sim/host.py::arduino_cli` tries the Simulator's private Arduino CLI, MCU Flasher's copy, then PATH. The setup window lives in `bootstrap_window.py`.

## Habits that keep it working everywhere

- Use pathlib, and read and write text as UTF-8.
- Expect spaces in every path. The owner's own checkout has them.
- Hide what only one system has behind a check, as `sim/engine.py::EngineThread` does for processor choice.
- Avoid symbolic links in the project. Windows and network shares handle them badly.
- Windows refuses to delete a file that any process still has open, also for a moment after that process was stopped. Make temporary folders with `ignore_cleanup_errors`, as `gui/esp_session.py` does.
- Builds that run side by side need a temporary folder each on Windows, or one of them fails now and then without a message. `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` sets it.
- A worker pool must never belong to a window. Deleting the window waits for the worker while it holds Python's lock, and the app freezes. Use the shared pool.
- On a network share, Windows can miss a file that was added from the other computer. `main.py` refreshes its own folders at start, so add a new package folder to that list.
- A busy Python thread starves the window far more on Windows than on Linux. See `sim/engine.py::EngineThread`, and `simulator-interface` for the circuit's own process.
- An emulator must never outlive the app, or it keeps a processor busy for ever. `gui/esp_session.py` ties it to the app: with setpriv on Linux, with a job on Windows, `sim/host.py::leash`. The circuit's process ends by itself when its input closes, and has that job as well.
- `sim/own_core.py::Link` starts the circuit's process from scratch on every system, with the app's own Python and without its site folder. So `sim/` may import only what comes with Python. Its messages go over standard input and output, so nothing in `sim/` may print there.
- End the processes that you start, together with their children, as `gui/uno_sketch.py::ArduinoSketchPanel.cancel` does.
