---
name: simulator-platforms
description: Running MCU Simulator on Windows and Linux. Covers the launchers, the Python runtime, private tools, first-time preparation, stored files, settings through environment variables and the code shared with MCU Flasher. Read before changing launchers, paths, downloads or anything that depends on the system.
---

# Platforms

The app supports AMD64 computers with Windows 10 and 11, Ubuntu, Linux Mint and Fedora. A change must work on all of them. If you could test only one, say which one in your report.

## Starting

People open `WINDOWS.exe`, `UBUNTU`, `LINUX_MINT` or `FEDORA`. The Linux ones only start `run.sh`. Their sources are in `launcher/`, and `launcher/build.sh` builds them.

Every start goes through setup, `bootstrap.py`. Its docstring lists **every** dependency of the simulator and where each one comes from. When you add an import, a program or a file that a fresh computer does not have, add it there in the same change, and try it on a system that has nothing installed.

1. The first step needs only Python's own library: `bootstrap.py::prepare_libraries` for Linux system libraries and `bootstrap.py::prepare_packages` for Qt and the other packages. MCU Flasher's own copy of Qt is used when it is complete.
2. The second step runs in `bootstrap_window.py::SetupWindow`, a design of its own: the icon's chip, with one copper trace from each of its seven pins to a step. The trace is that step's progress bar. `bootstrap.py::STEPS` is its list, after the Python packages, and a finished step logs a line that starts with its name, such as `Arduino CLI: 1.3.1`: the Uno processor, the emulators, Arduino CLI, the Uno compiler, the optional ESP32 compiler and the menu entry.
3. Then `main.py` replaces it. MCU_SIM_SITE tells it where Qt is.

- A step first checks what is there, by running it where that is possible, and does nothing when it works. So a second start takes about a second, and a damaged tool is repaired.
- A step prepares everything in a temporary folder and `bootstrap.py::publish` swaps it in, so a closed window never leaves half a tool.
- Downloads have a pinned version and a SHA-256. Keep that when you raise a version.
- `bootstrap.py::admit` refuses ARM and unsupported systems with a plain sentence. The Linux systems are MCU Flasher's own list.
- Errors that a person can act on are `bootstrap.py::SetupError`. The whole story is in `setup.log` beside the tools.

Some things are built by us and shipped in `prebuilt/`, because a person's computer cannot build them:

| File | Made by | Make it again after a change to |
| --- | --- | --- |
| The fast Uno processor, for each Python version | `build_avr.py` | `sim/avr/core.py` or its .pxd file |
| The ESP32 emulators for Windows and Linux | `build-qemu.sh` on Ubuntu 24.04 | `esp32-gpio.patch` or the QEMU release |

`selftest/test_bootstrap.py` fails when the fast processor does not match the source.

## Files for each system

- One folder can be used by a Windows VM and its Linux host at the same time. `sim/host.py::runs_here` therefore looks inside a program before using it, and `sim/host.py::TAG` keeps the tools apart. Find tools through `sim/host.py::private_tool`, never by a fixed path.
- `sim/host.py::PRIVATE_RUNTIME` holds prepared tools. `sim/host.py::build_cache` holds finished builds, and deleting it is safe. `sim/host.py::ESP_RUNTIME` holds the ESP32 compiler. Keep that path short on Windows, where the compiler cannot open a path over 260 characters.
- The theme choice is kept by `gui/theme.py::remember_theme`, and the Charge flow choice is in the same `gui/theme.py::saved_settings`. A selftest that changes either gives QSettings a folder of its own.

## Settings

| Variable | Use |
| --- | --- |
| MCU_SIM_ARDUINO_CLI | A certain Arduino CLI |
| MCU_SIM_BUILD_CACHE | Moves the stored builds, and an empty value turns them off |
| MCU_SIM_BUILD_JOBS | Parallel jobs when `build-qemu.sh` builds the emulators |
| MCU_SIM_EDITOR | `plain` keeps the simple text field instead of Monaco, which saves memory |
| MCU_SIM_QEMU_XTENSA, MCU_SIM_QEMU_RISCV32 | A certain ESP32 emulator |
| MCU_SIM_SITE | The folder with Qt, set by setup |

## Shared with MCU Flasher

Many files in `gui/` import from `../main`: the glass look, icons, menus, dialogs, the wiring drawing area and the Arduino CLI finder. The sketch editor loads Monaco from `../src/editor/bundle.js`. Those files belong to the other app. Use them as they are. If one must change, ask the owner, because it changes that app too. The project window, Resources, the setup window and the taskbar identity come from there as well.

## Habits that keep it working everywhere

- Use pathlib, and read and write text as UTF-8.
- Expect spaces in every path. The owner's own checkout has them.
- Hide what only one system has behind a check, as `sim/engine.py::EngineThread` does for processor choice.
- Avoid symbolic links in the project. Windows and network shares handle them badly.
- Windows refuses to delete a file that any process still has open, also for a moment after that process was stopped. Make temporary folders with `ignore_cleanup_errors`, as `gui/esp_session.py` does.
- Builds that run side by side need a temporary folder each on Windows, or one of them fails now and then without a message. `gui/uno_sketch.py::ArduinoSketchPanel.compile_sketch` sets it.
- A worker pool must never belong to a window. Deleting the window waits for the worker while it holds Python's lock, and the app freezes. Use the shared pool.
- On a network share, Windows can miss a file that was added from the other computer. `main.py` refreshes its own folders at start, so add a new package folder to that list.
- A busy Python thread starves the window far more on Windows than on Linux. See `sim/engine.py::EngineThread`.
- End the processes that you start, together with their children, as `gui/uno_sketch.py::ArduinoSketchPanel.cancel` does.
