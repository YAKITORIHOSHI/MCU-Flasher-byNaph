---
name: mcu-flash-gui-dev
description: "Develop MCU Flasher's shipping PySide6 GUI, the Workbench's HTML Preview and Schematic, readable Auto-Save fields, native keyboard ownership, overload/include/library navigation, glass popovers and menus with entrance motion, compact tab reveal, pairing and atomic saves, Developer Access tickets, persistent Ubuntu setup, forward-only source updates, passive serial monitoring and platform verification."
---

# MCU Flash GUI Development & Maintenance Skill

Current input/navigation/pairing/save, ticket and per-user installation rules
are in the canonical [.agents skill](../../../.agents/skills/mcu-flash-gui-dev/SKILL.md).
Follow that current contract when historical notes below differ. Developer Access
uses explicit paper dropdowns; workspace dropdowns retain cached glass, fade and
slide in, and Qt menus use GlassMenu. Navigation opens explicit includes and
installed-library declarations before a first compile. Native Windows 11
keyboard-routing verification remains pending until tested there.
Auto-Save delay must retain a full-width native text editor without spin-button
hit areas; styled `NoButtons` alone can hide its text. Verify mouse editing and
saved values in every theme. Keep app work on `main`; the repository has no CI
(its workflows were removed for good on 2026-11-27), so never add one back.

Use this skill when developing, debugging, or extending the **MCU Flash GUI** desktop application (`mcu_flash_gui.py`, `main/mcu_flash_gui.py`, `main/qt/`, `main/web_bridge.py`) and its supporting execution ecosystem on Windows 10/11.

The canonical current application guidance is
[`.agents/skills/mcu-flash-gui-dev/SKILL.md`](../../../.agents/skills/mcu-flash-gui-dev/SKILL.md).
Initialize Monaco with native theme/font/resource options and share one initial
source manifest. Compile/Upload wait for completed model loading, recovery and
acknowledged saves. Keep Ghost Sketch explicit in the startup selector. Preserve
incremental sketch objects and final actual-byte upload checks; use `nobuild`
only for verified images. Hard/Soft Reset share host/board/framework storage
independent of sketch projects and project Clean. Verify with owned fixtures.
Bootstrap source refreshes check the canonical GitHub `main` branch before a
standalone Windows or native Ubuntu launch, stage and verify a shallow
exact-commit clone under per-user state, preserve local user/runtime/installer
data and defer while a workspace is active. Windows restarts Bootstrap after
an update, and every start runs and logs the full installation checks; Ubuntu re-execs its launcher with a one-shot resume
marker. Git working copies are skipped; an immutable GitHub archive is only the
fallback when Git is unavailable. Use `direct/verify_app_update.py` and
`direct/verify_ubuntu_launcher.py` for isolated updater coverage.
Native Ubuntu requires 24.04 or newer, validated from installed OS-release
information before runtime preparation, installation, repair or services. Missing
or malformed data fails explicitly; rejection preserves all user resources.
Verify older-release rejection using isolated fixtures only.
Ubuntu admits 64-bit amd64/x86_64 and ARM64/aarch64, including capable Raspberry
Pis running Ubuntu Desktop 24.04/26.04. The October 16 correction supplies
compiled native root executables: `MCU_Flasher` for amd64 and
`MCU_Flasher-arm64` for ARM64/Pi. Double-click the matching CPU's file; both use
the existing Bash Bootstrap path. `build_launcher.sh` rebuilds those filenames
by default, accepts an explicit output path and rejects Windows `.exe` outputs.
The Bash fallback and desktop shortcut remain available. Keep Windows paths
and dependency ranges unchanged. See canonical guidance for the narrow ARM Qt5
bridge, copied-runtime repair, ELF checks and native ARM64 checks. Source `afe091a`
verified the shipped native executables through fresh Bootstrap, warm GUI launch
and ESP32 compilation on both Ubuntu LTS ARM64 runners. This is hosted CPU
evidence, not physical Pi USB/graphics verification. Keep Ubuntu's Click
`>=8.1.8,<8.2` constraint and metadata preflight aligned while PlatformIO uses the
deprecated parsing API. Existing incompatible versions must enter Bootstrap
repair; do not suppress deprecations or change Windows dependency ranges.

The AI Assistant's agent list starts an agent on one click; right-click offers
Uninstall only for installs `src/modules/agent_removal.py` recognizes, never while
the agent runs, keeping its settings and sign-ins, and the circled i opens a
disclaimer panel over the list. AI Changes gives each AI session its own section.
Monitor baud menus are the Arduino IDE's rates plus 1500000; ESP uploads offer
115200 to 2000000 and ask before 2000000. Windows Setup writes a Start menu entry
(`src/modules/start_menu.py`). Updates are always on, with no Skip Updates box.
Following logs (`main/qt/log_follow.py`) stay at the end through resizes. Verify
with `verify_ai_agents`, `verify_agent_maintenance`, `verify_ai_changes`,
`verify_baud_rates`, `verify_start_menu` and `verify_controls`.

Workbench places AI Assistant, HTML Preview, and Schematic in one pane.
Read root sources and unsaved editor snapshots off the Qt thread. Keep preview
requests local and require explicit Live mode for a device session. Public
Serial Monitor links go to the system browser. Schematic requires the board
in Controls and sketch GPIO. Use documented header positions for named
layouts and logical positions for generic boards. Keep its dialogs fixed to
the owning monitor's logical work area. Verify with `direct/verify_sketch_tools.py`.
Windows Bootstrap verifies WebView2 registration and prepares the runtime
when it is missing before opening the main workspace.

Cloud folder safety must reject Windows junctions on Python 3.11 too, using
the lstat mount-point tag only when `Path.is_junction` is unavailable. Preserve
modern Python, Ubuntu and cloud-placeholder behavior; verify native replacement
refusal without changing Windows launchers or dependency ranges.

Normal monitoring is passive; backend workers own checked intentional restarts.
Keep attached OpenCode in the right column and hidden assistants idle on project
changes. Workspace combo popups use cached frosted material; Developer Access uses paper mode. CMD uses local startup
and environment-bound pushd with owned-drive cleanup. Embedded child titles
include their PID. See the canonical skill and the monitor_connection,
cmd_directory and combo_popups verifiers for the exact contracts.

## Platform Scope

For native UI layout verification, use `direct/verify_ui_layout.py`
(there is no CI workflow any more). Include shown/hidden validation and long
feedback in Developer Access create/edit, login and connection forms. Field
contents remain top-aligned; category feedback spans the group below them.
Follow the canonical skill's queued measurement and bounded reading rules.
Use separate native Windows and Ubuntu fixtures, never live setup or accounts.

- Focus on the Windows main app, `mcu_flash_gui.py`, Windows launchers (`launcher.py`, `runThisOnWindows.vbs`, `src/launcher.cpp`, `src/launcher.cs`), and supporting modules.
- Treat real sketch files and unknown user content as visible, user-owned data.
  Hide only known app-generated project metadata, and keep it writable.

---

## Core Architecture Overview

The project provides a modern Windows desktop interface for compiling, flashing, and monitoring ESP32, ESP8266, and Arduino microcontrollers. The GUI architecture is built using native **PySide6 (Qt for Python)** in `main/qt/`, coordinated by the centralized asynchronous backend engine in `main/web_bridge.py` (`MCUWebBackendAPI`), with `mcu_flash_gui.py` acting as the root entry point forwarder.

### Key Components

1. **Native PySide6 (Qt) Desktop Application (`main/qt/` + `main/web_bridge.py`)**
   - High-performance, hardware-accelerated Qt interface, root window: `MCUMainWindow` (`main/qt/main_window.py`).
   - Coordinated by `MCUWebBackendAPI` (`main/web_bridge.py`), which manages background worker threads for compilation, uploading, serial monitoring, board catalog queries, and hardware resets.
   - **Cross-Thread Signal Bus Pattern**: Backend worker threads NEVER touch Qt widgets directly. All telemetry, logs, state transitions, and completion notifications are emitted via `QtSignalBus` (`main/qt/signals.py`) and routed to slots on the Qt main thread.
   - **Critical Operation Protection**: `MCUMainWindow.closeEvent` safeguards against closing the application during sensitive hardware writes (flashing firmware, erasing flash, bootloader recovery resets, and toolchain downloads) to prevent bricking connected microcontrollers or corrupting installations.
   - **Modular UI Suite**:
     - `main_window.py`: Root layout with resizable `QSplitter` panes and dockable bottom tabs.
     - `toolbar.py`: Action controls (Compile, Upload, Clean, Reset, Project, Settings), target board combobox, COM port selector, and baud rate selector.
     - `editor_panel.py`: Embedded offline Monaco Code Editor host (`QWebEngineView` + `QWebChannel`).
     - `console_panel.py`: Colorized build output with regex ANSI color parsing and autoscroll.
     - `serial_panel.py`: High-performance real-time serial monitor with line ending selector, baud rate dropdown, timestamp toggle, and quick send bar.
     - `terminal_panel.py`: Multi-session integrated terminal panel supporting PowerShell (`pwsh`) and CMD tabs.
     - `ai_panel.py`: Collapsible OpenCode AI assistant side panel.
     - `compat_panel.py`: Board compatibility matrix and GPIO pinout inspector.
     - `notif_panel.py`: Per-sketch notification log viewer.
     - `settings_dialog.py`: Preferences modal (themes, CPU jobs, auto-save, baud reset).
     - `project_dialog.py`: Project selector & new project scaffolding wizard.
     - `modify_dialog.py`: Project sketch file management dialog (add, rename, delete).
     - `download_dialog.py`: Board package & toolchain download manager with 3rd-party URLs support.
     - `theme.py`: Multi-theme QSS stylesheet generator (Cyberpunk Dark, Clean Light, Solarized Dark).

   **Startup readiness contract**
   - The main window is revealed behind a loading overlay while its UI components are laid out and painted. The overlay is removed only after layout is stable and the startup pass is complete.
   - Startup of an already-attached MCU is passive: never set manual reset pending or pulse DTR/RTS on initial connection. Reset only from explicit reset controls or the upload flow.

   **Project selection and cancellation contract**
   - Right-clicking the project title or icon opens the native picker; Cancel must safely close the dialog and leave the editor and monitor responsive. Project selector cancellation must be idempotent.

2. **Monaco Editor Frontend (`src/editor/index.html` + `bundle.js` + `qwebchannel.js`)**
   - Embedded offline via `QWebEngineView` and `QWebChannel` (`src/editor/qwebchannel.js`).
   - Self-contained HTML page backed by local offline Monaco `bundle.js` (no CDN dependencies).
   - Python-to-JavaScript bridge exposes `EditorApi` via Qt WebChannel.
   - **Tab bar** with drag-and-drop reordering, dirty-dot indicators, and persistent tab order.
   - **Ctrl+Click / F12 Go-To-Definition** with cross-file symbol resolution (`findProjectSymbol()`, `parseSymbolDetails()`), including built-in Arduino function registry (`BUILTIN_ARDUINO`).
   - **Ctrl+Hover** floating definition card with function signature, parameters, and return type.
   - **No live syntax checking**: compiling is the only code check; errors appear in the Build Console.
   - **AI Edit Diff & Glowing Highlights** — Line-level LCS diff with Monaco decorations:
     - 🟢 **Green glow** (pulsing CSS animation `greenGlowPulse`) + `+` gutter icon on added/changed lines.
     - 🔴 **Red glow** (pulsing CSS animation `redGlowPulse`) + `-` gutter icon on removed lines.
     - Floating banner with line count summaries and a quick **"Dismiss Glow ✖"** button.

3. **Dedicated AI Assistant Controller (`src/modules/dedicated_AI.py` & `main/qt/ai_panel.py`)**
   - Manages an **OpenCode AI** terminal session rendered directly inside a right-side collapsible panel.
   - Can be toggled visible/hidden dynamically via the `🤖 AI Assistant` toolbar button or `✖ Hide` header button.
   - `AIController` manages session lifecycle and a file-watcher for AI-applied edits.
   - When AI edits a file, `AIController` triggers editor reload, diff glow animation, and a notification entry.

4. **Project Terminal (`src/modules/project_terminal.py` & `main/qt/terminal_panel.py`)**
   - Full-featured integrated terminal using `pywinpty` + `xterm.js` (ConPTY backend).
   - Supports **PowerShell (`pwsh`)** and **Command Prompt (`cmd`)** sessions with dynamic multi-terminal tabs.
   - Switching and spawning shells maintains individual session state, scrollback, and prompt rendering.
   - Quick session controls: `[⌧ Clear]` (`Clear-Host` / `cls`) and `[🗑 Kill]` (frees background PTY worker).
   - Runs as a child process to avoid UI thread contention.

5. **Runtime Guards & Crash Detection**
   - **`src/modules/private_python_guard.py`**: Strict private Python runtime enforcer. Halts execution if triggered by system/desktop Python and seamlessly re-launches under `src/_python/python.exe`.
   - **`src/modules/crash_detector.py`**: Session sentinel, unhandled exception recorder, and startup crash recovery marker engine.

6. **Launchers & Native Wrappers**
   - `src/modules/launcher.py`: Python entry point for initializing configuration and launching the main GUI.
   - `src/launcher.cpp`: Native C++ executable wrapper that initializes environment variables and launches silently on Windows without popping a console window.
   - `src/launcher.cs`: C# launcher source (compiles to `MCU_Flasher.exe`).
   - `direct/runThisOnWindows.vbs`: Windows bootstrap launcher that normally uses the current user token, hides the console, and requests targeted UAC only for machine-level setup that requires it.

8. **Database & Notification Store (`src/dbs/` & `.mcu_flasher_build_cache/`)**
   - **Per-Sketch Notification Store**: Notifications are persisted per-project inside `<sketch_dir>/.mcu_flasher_build_cache/dbs_notif.json`.
   - Fallback global store: `src/dbs/dbs_notif.json`.
   - Managed via modular CRUD operations: `dbs_create.py`, `dbs_read.py`, `dbs_update.py`, and `dbs_delete.py`.

---

## File Map

```
MCU Flasher by Naph/
├── mcu_flash_gui.py                 # Root forwarder script (enforces private python & invokes main/)
├── MCU_Flasher.exe                   # Compiled native Windows launcher (from src/launcher.cs)
├── MCU_Flasher                       # Compiled native Ubuntu amd64 launcher
├── MCU_Flasher-arm64                 # Compiled native Ubuntu ARM64 / Raspberry Pi launcher
├── README.md                         # Comprehensive documentation, user guide & architecture
├── direct/
│   └── runThisOnWindows.vbs         # Windows VBScript bootstrap launcher
│
├── main/                             # Native PySide6 (Qt) Desktop UI & Backend Engine
│   ├── __init__.py                  # Public exports (MCUWebBackendAPI, main)
│   ├── mcu_flash_gui.py             # Desktop launcher, core checks & Qt application bootstrapper
│   ├── web_bridge.py                # Asynchronous backend controller & toolchain bridge
│   │
│   ├── qt/                          # Native PySide6 Desktop UI Panels
│   │   ├── main_window.py           # MCUMainWindow root window with dock splitters
│   │   ├── toolbar.py               # Action controls, board/port dropdowns, baud selector
│   │   ├── editor_panel.py          # Monaco Editor panel (QWebEngineView + QWebChannel)
│   │   ├── console_panel.py         # Colorized build and upload console output
│   │   ├── serial_panel.py          # Live serial monitor with baud control & send bar
│   │   ├── terminal_panel.py        # Embedded multi-session terminal panel (pwsh/cmd tabs)
│   │   ├── ai_panel.py              # Collapsible OpenCode AI assistant panel
│   │   ├── compat_panel.py          # Compatible boards viewer
│   │   ├── notif_panel.py           # Per-project notification viewer
│   │   ├── detached_editor.py       # Independent popped-out editor window wrapper
│   │   ├── settings_dialog.py       # Application preferences modal
│   │   ├── project_dialog.py        # Project selector & new project scaffolding wizard
│   │   ├── modify_dialog.py         # Project sketch file management dialog
│   │   ├── download_dialog.py       # Board package & toolchain download manager
│   │   ├── theme.py                 # Precision dark/light QSS stylesheet engine
│   │   └── signals.py               # Centralized QtSignalBus for thread-safe event routing
│   │
│   └── core/                        # Core Foundations & System Services
│       ├── constants.py             # Global constants, regexes, baud rates & telemetry
│       ├── theme.py                 # Theme class, color tokens & styling engine
│       ├── config.py                # Settings persistence, multi-instance PID locks
│       ├── file_utils.py            # Windows attributes (attrib +h), UNC paths, robust file I/O
│       ├── toolchain.py             # PlatformIO & Arduino CLI discovery, junctions
│       ├── board_catalog.py         # 460+ board definitions, dynamic catalog loader, USB IDs
│       └── board_compat.py          # Board compatibility detection & GPIO pin conflict analyzer
│
├── src/                              # Core System Modules, Offline Assets & Runtime Guards
│   ├── _python/                     # Private portable Python 3 runtime (hidden via attrib +h)
│   ├── .platformio-mcu-gui/         # PlatformIO core store (junctioned to avoid MAX_PATH)
│   ├── gui_config.json              # Persisted user settings (themes, baud rates, auto-save)
│   ├── launcher.cpp                 # Native Windows C++ executable wrapper source
│   ├── launcher.cs                  # Native Windows C# launcher source
│   ├── resources.rc                 # Windows executable resource definition
│   │
│   ├── modules/                     # System Services & Execution Drivers
│   │   ├── bootstrap.py             # Windows dependency & runtime bootstrapper
│   │   ├── launcher.py              # Application coordinator & AppUserModelID configurator
│   │   ├── private_python_guard.py  # Strict private Python runtime enforcer
│   │   ├── crash_detector.py        # Session sentinel & crash event recorder
│   │   ├── dedicated_AI.py          # OpenCode AI assistant process controller
│   │   ├── project_terminal.py      # Standalone project terminal server & PTY backend
│   │   ├── arduino_lib_req.py       # C++ header dependency scanner & library downloader
│   │   ├── detector.py              # USB serial port auto-detection & board probing
│   │   ├── downloader.py            # Resumable downloader with SHA-256 validation
│   │   ├── win_subprocess_hide.py   # Windows CREATE_NO_WINDOW subprocess suppressor
│   │   ├── reset_editor.py          # Editor state reset utility
│   │   ├── setup_ide_paths.py       # Dynamic compile_commands.json path re-navigator
│   │   └── get-platformio.py        # Bundled official PlatformIO installer script
│   │
│   ├── editor/                      # Offline Monaco Editor Web Assets
│   │   ├── index.html               # Monaco Editor host page with QWebChannel bridge
│   │   ├── bundle.js                # Offline Monaco Editor JS bundle (no CDN)
│   │   ├── qwebchannel.js           # Bidirectional Qt-to-JavaScript communication bridge
│   │   ├── editor.worker.js         # Monaco Editor web worker
│   │   └── *.ttf                    # Offline icon and font assets
│   │
│   ├── assets/                      # Shared Graphical Assets
│   │   ├── mcu_icon.ico             # Application icon
│   │   ├── icons/                   # Custom SVG/PNG checkbox and control assets
│   │   └── xterm/                   # xterm.js assets for terminal/AI panels
│   │
│   └── dbs/                         # Persistent JSON Databases & Notification Stores
│       ├── bootstrap_config.json    # Bootstrap settings (updates are always on)
│       ├── arduino_browser_settings.json # Board browser user preferences
│       ├── arduino_cli_path.txt     # Cached Arduino CLI binary path
│       ├── dbs_notif.json           # Global notification fallback store
│       ├── dbs_create.py            # Notification DB CRUD: create
│       ├── dbs_read.py              # Notification DB CRUD: read
│       ├── dbs_update.py            # Notification DB CRUD: update
│       └── dbs_delete.py            # Notification DB CRUD: delete
│
├── installers/                      # Offline Binaries, Toolchains & USB Drivers (Git LFS)
│   ├── .handsoff/                   # Portable Python runtime installers (python-*-amd64.exe)
│   ├── CP210x/                      # Silicon Labs CP210x USB drivers
│   ├── CH34x/                       # WCH CH340 / CH341 USB serial drivers
│   ├── arduino-cli.msi              # Bundled Arduino CLI installer
│   ├── MicrosoftEdgeWebview2Setup.exe # Bundled WebView2 installer
│   └── msys2-*.exe                  # Bundled MSYS2 build tools
│
├── soft_reset/                      # App-Owned Reset Templates & Exact-Board Caches
│   ├── soft_reset_project/          # Minimal PlatformIO reset template for ESP32 / non-AVR
│   └── soft_reset_project_uno/      # Minimal PlatformIO reset template for Arduino AVR
│
├── index_json/                      # Board and library index caches
├── .mcu_flasher_build_cache/        # Per-board build caches and workspaces (hidden, gitignored)
└── logs/                            # Runtime diagnostic logs, crash dumps & mutex locks
```

---

## Key Workflows & Guidelines

### 1. Modifying Native Qt GUI Layout & Panels (`main/qt/`)
- The main window is `MCUMainWindow` (`main/qt/main_window.py`).
- Panels inherit from `QWidget` or `QFrame` and connect to `signals` (`main/qt/signals.py`) or call methods on `self._backend` (`MCUWebBackendAPI`).
- Colors, borders, and margins must come from `main/qt/theme.py` stylesheets or palette tokens.
- **Thread Safety**: NEVER call Qt widget methods (`setText()`, `setEnabled()`, `setCurrentWidget()`) from worker threads. Always emit Qt signals (`self.emit(event, data)`) or schedule execution via `QTimer.singleShot(0, callback)`.
- **Detached Windows**: Popping out editor or panels into `MCNDetachedEditorWindow` must handle close events cleanly by calling re-attach callbacks on the main thread.
- **Critical Operation Protection**: `closeEvent` checks backend state (`is_busy`, `_current_op_phase`, `active_operation`). Destructive phases (`"flashing"`, `"writing"`, `"erasing"`, `"resetting"`, `"cleaning"`) or active toolchain downloads block exit with an explanatory warning. Pure compilation (`"compiling"`) is safely cancellable.

### 2. Modifying the Monaco Editor (`src/editor/index.html` + `qwebchannel.js`)
- Hosted inside `editor_panel.py` using `QWebEngineView`.
- Bidirectional Python ↔ JS bridge:
  - Python calls JS via `evaluate_js("functionName()")`.
  - JS calls Python via `window.pywebview.api.methodName()` (polyfilled through `QWebChannel`).
- Monaco decorations (`deltaDecorations`) are used for diff highlights and hover cards.
- **AI Edit Diff & Glow**: When the AI edits a file, the editor runs a line-level LCS diff and applies animated pulsating CSS classes (`.ai-edit-added-line` for green glow, `.ai-edit-removed-line` for red glow).

### 3. Toolchain & Serial Monitor Execution Pipeline
- **Unified PlatformIO Toolchain Engine**: All microcontroller architectures (ESP32, ESP8266, AVR) compile through the PlatformIO SCons build engine using parallel CPU workers.
- **On-Demand Board Toolchain Preparation**: Downloaded board packages automatically prepare toolchains during first compile (`prepare_platformio_board_toolchain()`) without requiring an application restart.
- **Process Scheduling Priority**: Background compiler subprocesses are launched with `BELOW_NORMAL_PRIORITY_CLASS` (`0x00004000`) on Windows, ensuring the Qt event loop, Monaco editor, and serial monitor remain responsive under full CPU load.
- **Operation Phase Scoping**:
  - `_active_operation == "compile"`: Serial Monitor, Reset DTR/RTS pulse, Baud Rate selection, and Send bar remain **fully functional and active**.
  - `_active_operation in ("upload", "flash", "reset")`: Flashing tools take exclusive ownership of the COM port; Serial Monitor is temporarily paused and auto-resumes once flashing completes.
- **Post-Upload Silent Auto-Reset & Tab Parity**: Upon successful upload or reset, the application automatically switches to the Serial Monitor tab after a 500ms delay after the backend has completed its declared restart; GUI callbacks never pulse hardware. If an error occurs, focus remains on the Build Console.
- **Reset on Baud Change**: Configurable preference (`reset_on_baud_change`) to toggle automatic DTR/RTS reset pulses when switching baud rates.

### 4. Remote / UNC Network Path Pipeline
- `is_unc_or_network_path()` detects UNC paths (`\\server\share`) and network drives.
- `_map_unc_for_build()` maps UNC shares to free drive letters for subprocess CWD compatibility.
- `_unmap_unc_after_build()` cleans up mappings in `finally:` blocks.
- `_remote_workspace_root()` routes build workspaces to local fast storage to avoid SMB `.sconsign*.dblite` locking errors.

### 5. Bootstrap & First-Run Pipeline (`src/modules/bootstrap.py`)
- `_heal_private_python_runtime()`: Auto-detects and repairs damaged/missing portable Python.
- `_ensure_platformio_core_prebuilt()`: Downloads pre-built PlatformIO toolchain zip with progress bar, resume, and SHA-256 verification.
- **Strict Private Python Guard**: `src/modules/private_python_guard.py` ensures the application never executes under desktop/system Python.
- Progress reporting is streamed inline with download percent, speed (MB/s), and extraction progress.

---

## Verification & Testing Checklist

- [ ] **GUI Launch**: Verify application opens cleanly with `python mcu_flash_gui.py` or double-clicking `MCU_Flasher.exe`.
- [ ] **Hardware Core Requirements**: Verify systems with fewer than 4 logical cores are blocked with a clear compatibility warning.
- [ ] **Manual Startup Hardware Selection**: On startup, verify that no board and no port are automatically selected, and action buttons (Compile, Upload, Reset) remain disabled until the user manually selects them.
- [ ] **Critical Operation Protection**: Verify attempting to close the application during active flashing, erasing, or downloading triggers a safety warning and keeps the app open.
- [ ] **Compile Phase Serial Monitor**: Verify Serial Monitor remains open, streaming, and fully functional (Reset DTR, Baud selection, Send bar) while compiling.
- [ ] **Upload Phase Serial Lock & Parity**: Verify Serial Monitor is paused during flashing, switches to Serial Monitor tab after 500ms on success, issues silent reset pulse, and auto-resumes monitoring.
- [ ] **Error Visibility Retention**: Verify failing an upload or compile keeps the Build Console focused so error logs are immediately readable.
- [ ] **Reset on Baud Change**: Verify toggling the setting in Settings Dialog reboots the MCU on baud change when enabled, and preserves state when disabled.
- [ ] **Monaco Editor**: Verify the offline editor loads, tab switching and syntax highlighting work without internet connectivity.
- [ ] **Project Terminal**: Verify terminal spawns, multi-terminal tabs work, shell switching (`pwsh` ↔ `cmd`) operates cleanly, and clear/kill functions operate as expected.
- [ ] **AI Assistant & Diff Glow**: Verify OpenCode AI panel connects, edits trigger green/red glowing lines, and the dismiss banner clears highlights.
- [ ] **Remote/UNC Paths**: Verify compilation and upload succeed from a UNC share (`\\server\share\sketch`).
- [ ] **Syntax Compilation**: Run `python -m py_compile main/mcu_flash_gui.py` — must pass with zero errors.
