# Lite verification

## Linux Mint, Pop!_OS and Fedora (main app round of 2026-12-31)

- The fault: the setup admits these systems, but Lite's worker had its own rule and ended with "Lite supports native Ubuntu
  24.04+ and Windows 10/11 x64 only". It now asks the main app's list, and `tools/verify.py` (259 checks) admits all four.
- Linux Mint 22.3 on a Celeron N4120 with Intel graphics: Blink opened and compiled for an Uno in 9.8 s. Two terminals, the
  list hidden and shown, resizing and all sample symbols work; idle takes 3% of one core.
- Not tried: Pop!_OS, Fedora, and an upload from Mint.

## Start without OpenGL 2.0, terminal list and drawing (main app round of 2026-12-31)

- The fault: on a Windows without a graphics driver Lite closed with "egui_glow requires opengl 2.0+". In the Windows 11 VM
  the whole Bootstrap now sees that, places Qt's `opengl32sw.dll` as `LITE-MODE/opengl32.dll` and opens Lite.
  `direct/verify_lite_launch.py` covers it, and the plain message when Lite still cannot start.
- 110 Rust tests pass (one is ignored) and strict Clippy has no warnings.
- `WINDOWS.exe` in that VM, with a stand-in for the Python worker: PowerShell and CMD side by side through the app's own
  `OpenConsole.exe`, the list hidden and shown, the pane dragged smaller and larger without a doubled or lost line, and a
  terminal ended by its cross.
- `UBUNTU` on a private X11 display: nano, top, less and a curses program with the mouse, links, selection past the edge,
  light and dark. A drag of the pane tells the shell one size.
- Load while the tools start, drawn by the processor: 0.8 cores instead of 7.5. Idle: about 12% of one core, as before.
- `tools/verify_layout.py` renders all previews. All three programs are rebuilt; the Linux ones need nothing newer than
  GLIBC_2.39. After the runs in the VM `WINDOWS.exe` was built once more to take the builder's folder names out of its texts.
- A clean copy of the commit with an empty home on a private display: the setup ran through and Lite opened.
- Not tried: a file dropped on the terminal, Linux's middle-click paste, a real PC without OpenGL 2.0.

## Uploads over USB on Linux (main app round of 2026-12-29)

- The fault on the last version: Lite's worker compiled a sketch, then stopped at the upload with "Ubuntu Reset requires
  MCU Flasher's private Python runtime". The same run passes now.
- Ubuntu 26, an ESP32-S3 on a USB serial chip (`/dev/ttyACM0`): project, board, port and Upload through Lite's worker at
  460800 baud, once with a `data` folder. Lite reported success and the sketch printed its first line after the restart.
- Ubuntu without a board: an emulated ESP32-S3, an Uno's bootloader on a pseudo terminal and an ArduinoOTA receiver each
  held exactly the built firmware. An emulated classic ESP32 stops in esptool's stub, with esptool alone too.
- Windows 11 with the same board (`COM3`): Lite's backend wrote a build made on Ubuntu at 460800 baud, restarted the board
  and showed the sketch's output. Compiling and pressing Upload in the window was not repeated there: the fault was Linux's.
- `tools/verify.py` 255 checks, `tools/verify_upload.py` 7, preparation 62, shared store 20, history and search 30,
  resources 16 and Developer Access 25 pass on Ubuntu; on Windows 251, 5, 60, 19, 30 and 16, without Developer Access.
- Not tried: an ESP8266, a classic ESP32 board, a real Uno, Wi-Fi to a real board, and a USB port of the ESP32-S3 itself.

## Its own window frame, Markdown pages and USB access (main app round of 2026-12-28)

- 96 Rust tests pass (one is ignored) and strict Clippy has no warnings; `a_shell_works_in_the_sketch_folder_and_outlives_a_hidden_pane`
  needs an ordinary account, not root. `the_header_moves_and_closes_the_window_even_behind_a_dialog` and
  `a_markdown_file_shows_as_a_page_and_its_links_open` cover the new parts.
- `tools/verify.py` (232 checks), resources 16, shared store 20 and Developer Access 25 pass.
- Moved, resized, maximized and restored with a real pointer on X11 (openbox), on Wayland (weston) and, as `WINDOWS.exe`,
  under Wine 9. Lite was used with its real Python tools and a sketch with a README. Windows itself is not checked yet.
- egui kept a second style for the system's other theme, so Lite looked wrong on a light Windows: `apply_theme` now sets the theme.

## Open sketch without a title bar (main app round of 2026-12-25)

- 91 Rust tests pass (one is ignored) and strict Clippy has no warnings.
  `open_sketch_looks_like_the_setup_windows_and_keeps_what_its_title_bar_did` checks the round corners, moves the window
  by its heading and closes it with **Close**.
- `tools/verify_layout.py` renders all previews with the new `UBUNTU`, down to `smallest-project` (360x240).
- All three programs are rebuilt with zig 0.14.1; `UBUNTU` and `UBUNTU_ARM64` need nothing newer than GLIBC_2.39.

## Code editor, terminal, file view, key priority and icon (main app round of 2026-12-22)

- 88 Rust tests pass (one is ignored) and strict Clippy has no warnings. They cover the editor's undo, find,
  saving and unsaved-change questions, the terminal's keys, colors and scrolling, the file view, the board and
  sketch menus' width, and the port list that refreshes by itself.
- The Python tools pass: `tools/verify.py` 228 checks (reading and saving sketch files, a file changed outside Lite,
  the Local/Global key choice that Clean keeps), preparation 62, shared store 20, history and search 30, resources 16,
  Developer Access 25.
- `tools/verify_layout.py` renders all 46 previews with the new `UBUNTU`, including `code`, `code-narrow-dark`,
  `terminal` and `terminal-short-dark`. `assets/preview.png` and `preview-dark.png` are its `wide` previews.
- All three programs are rebuilt with zig 0.14.1: `UBUNTU` and `UBUNTU_ARM64` need nothing newer than GLIBC_2.39, and
  `WINDOWS.exe` holds all eight pictures of `assets/lite.ico`. Main's `direct/verify_lite_launch.py` (10 tests) passes.
- On Windows 11 (a VirtualBox machine, started from Program Files) `WINDOWS.exe` opens a sketch, colors its code, types
  below the last line, saves with Ctrl+S and runs PowerShell in the sketch folder. The machine's display adapter has no
  OpenGL 2, so Qt's software `opengl32.dll` stood beside the program for this test; Bootstrap now
  places it by itself.

## Boot bar, action locks and Serial clear default (main app round of 2026-12-21)

- 73 Rust tests pass, including `hard_reset_leaves_only_the_connected_boot_row` and
  `an_action_locks_the_project_selector_and_cloud`. Clear Serial Monitor on Action
  now starts checked in `Preferences::default()`.
- All three launchers are rebuilt with zig 0.14.1 as in the Flavour round.

## Flavour (main app round of 2026-12-20)

- 71 Rust tests pass, including `flavour_keeps_the_workers_description_and_lists_each_menu`.
- `tools/verify.py` (202 checks) now checks that Lite builds in the original sketch's
  `.mcu_flasher_build_cache`, the one the main app uses, and that Clean empties it while
  the private copy gets no cache. The other tools (shared store, history and search,
  resources, preparation, Developer Access: 153 checks) pass.
- Main's `direct/verify_flavour.py` builds a sketch in the main backend, then in a
  Lite-style private copy: nothing recompiles and `platformio.ini` is not rewritten.
- `tools/verify_layout.py` renders all previews with the Flavour button in the header.
- All three launchers are rebuilt with zig 0.14.1 (`UBUNTU` and `UBUNTU_ARM64` need
  nothing newer than GLIBC_2.39; `WINDOWS.exe` is a GUI-subsystem UCRT build with its
  icon resource). `direct/verify_lite_launch.py` (10 tests) passes; `UBUNTU --preview`
  opens and stays up on Mint 22.
- Clippy reports two errors in the link code (`links.rs:167`, `ui.rs:4642`) that came
  before this round, and `cargo fmt --check` lists older files; neither was changed here.

## About, port status and USB access (main app round of 2026-12-15)

- 62 Rust tests pass, including `one_click_on_the_logo_opens_about_even_while_starting`
  (five clicks still wait for the Python tools) and
  `port_mark_colors_follow_the_monitor_state`. Clippy has no warnings.
- `tools/verify_layout.py` renders all 39 previews on a private Xvfb, including the
  new `about` (900x600) and `about-dark-smallest` (360x240); the Wi-Fi mark sits on
  the Serial port caption line in `wifi-question`.
- `run.sh` picks up `dialout`/`uucp` through `sg` only when the account is listed in
  the group, this session lacks it and `sg` grants it without a password; checked
  with stub `getent`, `id` and `sg` for each case, including a missing `uucp` group.
- All three launchers are rebuilt: `UBUNTU` and `UBUNTU_ARM64` with cargo-zigbuild
  for glibc 2.39, `WINDOWS.exe` linked by zig (GUI subsystem, Universal C Runtime).
  Main's `direct/verify_lite_launch.py` (10 tests) passes.
- Not yet seen in a running Lite window on Mint, Ubuntu or Windows.

## Port list, monitor options and sketch switch (main app round of 2026-12-13)

- 60 Rust tests pass, including `the_port_list_fits_every_port_without_scrolling`
  and `monitor_options_sit_at_the_bottom_left_under_the_output`;
  `streaming_monitors_keep_fixed_viewports_and_row_heights` now expects only the
  options row under the output. Clippy has no warnings.
- `tools/verify_history_search.py` (30 checks) opens another sketch in the same
  worker and checks that the board and port are cleared, the monitor stopped and the
  port claim released.
- Both launchers are rebuilt with these changes. `UBUNTU` is linked through
  cargo-zigbuild for `x86_64-unknown-linux-gnu.2.39` and needs nothing newer than
  GLIBC_2.39; the copy it replaces asked for GLIBC_2.43, which Mint 22 and Ubuntu
  24.04 do not have. `WINDOWS.exe` is a GNU cross-build linked by zig: GUI
  subsystem, icon resource from `zig rc`, and the Universal C Runtime that
  Windows 10 and 11 include, with no MinGW DLL. Main's `direct/verify_lite_launch.py`
  (10 tests) passes.
- Not yet seen in a running Lite window on Mint, Ubuntu or Windows.

## Wi-Fi (OTA) boards

- 52 Rust tests pass, including Upload gating for a Wi-Fi port, Disconnect while a
  Wi-Fi monitor retries, and typing the OTA password into the modal question.
  Strict Clippy passes for Linux and Windows GNU.
- The 156 worker checks select a Wi-Fi address as a port and refuse Upload to it
  for boards without ArduinoOTA before preparation. They pass the upload's
  questions to the window and its answers back, also during the upload, and run
  Connect, Send, a baud change and Disconnect against a localhost command server.
  Preparation (60), shared store (20) and history and search (28) pass as well.
- Main's `direct/verify_ota.py` (30 tests) covers the monitor's reconnects and
  the uploads against a simulated ArduinoOTA board.
- The rebuilt Ubuntu launcher passes 35 renderer captures on an owned Xvfb,
  including the Wi-Fi question at 900x600 and 360x240. UBUNTU and UBUNTU_ARM64
  keep the glibc 2.39 floor. A physical board, mDNS discovery in a running Lite
  window and native Windows remain unverified. Hashes are in the
  [Wi-Fi record](evidence/wifi-ota-boards.json).

## Remembered window, two-column Resources and start-up Stop

- Forty-one Rust tests pass. They cover the state file's round trip and damaged or
  impossible values, dark mode before the first frame, the size kept while
  maximized, the last board and sketch dispatched once after the worker's first
  idle state, Resources' columns at 100-200% and its stacked form, the shared dialog
  size, and the baud in the Serial monitor with the upload speed in Connection.
- The 113 worker checks cover one row per build target, saved names that follow
  their board without guessing, restored speeds and boards, and Lite's own start
  without Stop. The 20 shared-store checks require a stale Stop to change nothing
  and closing during that start to cancel it safely. Preparation (60), history and
  search (28), resources (15) and Developer Access (25) pass as well.
- The rebuilt Ubuntu launcher passes 28 renderer captures and an end-to-end run on
  an owned Xvfb with throwaway state: it reopens dark from its first frame with its
  size, monitor tab, speeds and board. It keeps the glibc 2.39 floor. Real Uno and
  Nano builds and nine upload reuse decisions pass in an owned fixture.
- The Windows launcher passes a GUI cross-build and Clippy. Native Windows and
  physical USB verification remain pending. Hashes are in the
  [window state and resources record](evidence/window-state-and-resources.json).

## Open sketch source refresh

- The 60 preparation checks cover an atomic external save while idle, an
  unchanged poll, and a same-length save with its original timestamp during
  tool preparation. Upload rejects the older build receipt. A save during
  an active upload refreshes after the operation ends. An empty latest source
  refuses dispatch. The 103 worker checks include a file added during capture.
- Real PlatformIO builds pass for Uno and Nano using prepared packages copied
  into an isolated fixture. The unchanged build retains its objects and a
  source edit recompiles the sketch. Nine upload reuse decisions pass with
  the device boundary mocked.
- Thirty Rust tests, strict Clippy for both launcher targets, seven main
  runtime and build verifiers, and 18 Ubuntu renderer captures pass. The
  Ubuntu launcher retains the glibc 2.39 floor. Windows validation covers a
  GUI cross-build and linting. Source and launcher hashes are in the
  [open sketch refresh record](evidence/open-sketch-refresh.json).

## Sketch and board pickers and ticket dashboard

- Thirty Rust tests pass, including resize of the same open picker at
  100–200% scaling, visible confirmation controls, reopening on the current
  board, repeated board search and folder chooser results.
- The worker passes 102 checks in isolation. History, search, preparation,
  resources, shared storage and Developer Access fixtures pass as well.
  Project routing checks cover source files, validation before opening a new
  window and refusal of invalid or occupied folders.
- The main portal passes 42 tests. The dashboard layout passes at 100–200%
  Qt scales, including the wide filter row, aligned laptop fields, count
  tiles inset from the ribbon and the short dashboard's scroll area.
- The rebuilt Ubuntu x64 launcher passes 18 Glow previews on an owned Xvfb
  display and retains the glibc 2.39 floor. The Windows x64 GUI launcher passes
  cross-build and Clippy. Native Windows desktop and physical USB verification
  remain pending. Source and launcher hashes are recorded in
  [picker-layout verification](evidence/picker-layout-verification.json).

## November 15 — shared Bootstrap and renderer follow-up

The November 15 handoff follow-up is recorded in
`evidence/handoff-2026-11-15.json`: local glass lifecycle, Bootstrap console/parser
and repaired serial/platform fixtures pass. At that checkpoint the Lite sources
and launchers matched the four passing native Windows/Ubuntu jobs at `6739cb0`.
The follow-up Python files had their own native qualification.

## November 14 — one physical package store and cleanup

The shared-store follow-up supersedes the earlier independent-copy design.

- Fifteen shared-store checks pass on Ubuntu: duplicate verification, unique and
  conflicting packages, active-window/build exclusion, cross-drive migration,
  internal link relocation, settings/recovery preservation, concurrent readers,
  one progress row per package and responsive/cancellable startup cleanup.
- Twenty-two main package coordination checks pass, including different product
  event roots and the previous event-root namespace.
- Twenty-seven Rust tests and strict Clippy pass. A regression test first
  reproduced the lost startup sketch, then verifies waiting through catalog/
  cleanup work and dispatching only once. Supplied native binaries are rebuilt.
- Eight Bootstrap/Lite launch checks pass. Lite's headless runtime check and the
  main runtime check both pass on the local host; no setup or installer was run
  during fixture checks. The local main runtime's missing pinned LLVM binding
  was separately repaired before its read-only check.
- A real ESP32 Arduino compile uses the existing physical main tool store while
  another reader lease is active. Both initial and unchanged actions succeed
  without changing any packages; the unchanged action compiles zero objects.
  Uno/Nano compiler and nine certified Upload-reuse checks also pass in owned
  storage, with the physical device boundary mocked.
- An authorized local cleanup removed 18 byte-verified duplicate packages and
  retired Lite caches, reclaiming 5,244,058,033 bytes. A second cleanup removes
  nothing. Lite's remaining state is approximately 83 MiB. No user settings,
  sketches, protected project caches or recovery journals were removed.

The current source/binary hashes and sanitized receipts are recorded in
`evidence/shared-store-2026-11-14.json`. Windows CI runs the same shared-store
checks (the POSIX symlink case is excluded there); native Windows 11 and physical
USB qualification remain separate.

## November 14 — prepared resources and short Developer Access

Local Ubuntu 26.04 x64 verification for this repair:

- 26 Rust tests and strict Clippy pass, including native find-key input, Unicode
  match offsets, stale sample-chunk rejection and the existing scaled layout matrix.
- Lite checks pass: 99 worker/isolation checks, 53 preparation/cancellation checks,
  25 history/readiness checks, 15 resource checks and 26 Developer Access checks.
  Resource fixtures use fake main stores and downloaded libraries, prove exact
  target preservation and leave main-store bytes unchanged. No downloads occur.
- Shared Bootstrap routing passes five recorded checks, including cold Ubuntu
  repair returning to Lite, the Windows visible-launch parameters and refusal of
  other Linux hosts before setup. No real installer or workspace is launched.
- Main runtime, controls, owner tickets/service, package browser, target resolution,
  file access, installation/source inventories, Bootstrap updates/window/promotion,
  Ubuntu launcher, library samples, incremental builds and shutdown checks pass.
  Shutdown needed a run outside the workspace sandbox for Chromium's own sandbox.
- Real hardware-free Uno and Nano compilation and nine certified Upload-reuse
  decisions pass. The final device dispatch is mocked; no serial port is opened.
- Fifteen real Rust renderer captures pass on an owned Xvfb display, including
  installed resources and light/dark/short sample viewers. The supplied Ubuntu
  executable retains the glibc 2.39 floor. The Windows x64 executable is cross-built
  with the GUI subsystem; native Windows/Windows 11 and physical USB checks remain
  separate qualification. Updated CI retains those native host gates.

See `evidence/resources-and-portals-2026-11-14.json`; captures and compiler logs are
under `temp/critical-lite/` and `temp/compile-proof/`. No live project caches,
accounts or AI journals were changed.

## November 14 — first-come serial port ownership

A reported takeover was traced through the kernel log: the CH340 board dropped
off USB, the main app released its claim on disconnect, and Lite could then take
the port until a replug. Claims now survive drops on both hosts. Ninety-seven
Lite worker checks include a dropped port staying reserved and its return being
reselected without connecting; main's Ubuntu-ports, runtime, projects (owner
naming, cross-product marking), connection-loss, performance, monitor, upload
and hygiene verifiers pass. The Lite Windows workflow runs the same checks natively.
A real offscreen Qt combo confirms main disables held ports, with keyboard and
wheel skipping them. The Ubuntu All Apps entry for Lite validates with
desktop-file-validate; user-install checks cover setup registration, the
next-launch refresh for earlier installations and portable folders staying out.

## November 14 — multiple windows, modal dialogs and shared ports

Twenty-four Rust checks pass, including modal input blocking (the workspace and a
covered Resources window refuse interaction), Escape, Open sketch fitting its
content (neither 420-point blank space nor collapsed), compact dialog action rows
and independent-window launch arguments. Strict Clippy passes for Ubuntu and the
Windows GNU target. Ninety-five hardware-free worker checks include two real
workers sharing one state directory (the second reuses the running backend
snapshot), the main app's port claims refused in Lite and Lite's visible to the
main app, Connect rechecks, a busy peer settings lock ending a claim within its
budget, one Lite window per sketch, Stop during a package-lock wait and a single
Developer Access portal. History/search (25), preparation (53) and Developer
Access (25) checks and the main port/monitor/upload/project verifiers pass.

Both launchers are rebuilt: Ubuntu x64 with the glibc 2.39 floor through
cargo-zigbuild, Windows x64 as a GNU cross-build with GUI subsystem and icon.
Eleven Glow previews from the rebuilt Ubuntu executable pass on an owned Xvfb.
Native Windows, Windows 11 and physical USB port sharing remain separate gates.
See `evidence/multi-window-2026-11-14.json`.

## November 14 — screen fit, visible portal and cancellation

Local Ubuntu evidence covers the rebuilt Ubuntu x64 release, with the glibc 2.39
floor verified, and a Windows x64 cross-build with GUI subsystem/system DLLs.
Eleven actual Glow/software-OpenGL previews run on an owned Xvfb display: wide
Light/Dark, compact Light/Dark, short diagnostics, compact controls, 360×240
controls/project/board resources, portrait board picker and short Resources.
The guide's preview images come from that rebuilt release executable.

Twenty Rust regressions cover native-scale logical fitting, screen changes,
100–200% simulated widget layouts, persistent Stop/phase transitions, card and
scrollbar clearance, monitor rims, dialog bounds, foreground permission policy,
history and stable streaming. Locked check, strict Clippy and formatting pass.
Hardware-free Python checks cover worker Stop authority, real silent/dripping
child cancellation/deadlines, exited-parent descendant cleanup, unrelated process
preservation, publication races, isolated histories and the real portal helper.
Main portal checks exercise actual workspace input during create/edit/settings
forms and notices, maximized reuse, and owner closure during queued work.

Shared main runtime, controls, owner-ticket service, installation, source inventory,
Bootstrap promotion/Ubuntu window, hygiene, taskbar and shutdown checks pass in
owned fixtures. Chromium runtime/shutdown need unsandboxed local IPC; the same
sandbox refusal was reproduced against the unchanged baseline before a passing
isolated rerun. No device, real account, vault or package download was exercised.

The expanded Lite workflow runs both supplied release executables' actual native
Rust renderer on Windows and Ubuntu, alongside the logical widget matrix, Python worker/preparation/history
checks and real Qt helper. Native Rust host DPI, forced native Qt scale and
simulated egui scale evidence are distinct. Updated native Windows CI evidence
will be recorded after the repository push; Windows 11, Wayland/mixed-monitor
interaction and physical USB remain separate gates. See
`evidence/screen-and-access-2026-11-14.json` for local receipts and artifact hashes.


## Windows interaction repair

Thirteen Rust checks cover actual logo pointer events (including five releases in
one frame and a discarded layout pass), the main-style board picker at five
fractional scales, readiness and stable streaming monitors. All 98 existing
Python checks pass. Twenty Developer Access checks now run the actual helper
entry point in a separate process with fixture accounts and blocked vault/network:
ready acknowledgement, literal activation, one window, responsive authentication
and clean close. This exposed and fixed a buffered-stdin shutdown crash.

Both supplied launchers are rebuilt. Strict Clippy, formatting and main runtime
checks pass. Owned Xvfb captures cover the revised picker and existing themes.
The Lite Windows workflow runs Rust natively and the real Qt helper at five scales
on Python 3.11/3.14. Both jobs passed on Windows Server 2025:
13 Rust checks, strict Clippy, 47 worker checks, 25 history/readiness checks and
23 preparation checks per runtime (three symlink cases require privileges the
runner lacks). All ten real portal launches passed startup, activation, auth
layout and clean close; each reported itself active, including at 200%.
See [the native run](https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/actions/runs/43453179689)
and evidence/windows-repair-native-2026-11-13.json. Windows 11, the native Rust
renderer/driver interaction and physical USB remain separate manual gates. See evidence/windows-repair-2026-11-13.json.

## Consistent colors

- One theme drives all fields, combos and menus. A Rust check opens a real
  dropdown in both themes and asserts the shared surface/outline, hover without
  box changes, and at least 4.5:1 contrast for text on every surface and button tone.
- 9 Rust checks, strict Clippy, formatting and 111 Python checks (48 base,
  25 preparation, 25 history/search, 13 Developer Access) pass. 11 previews were
  rendered on an owned Xvfb display.
- Both launchers are rebuilt (Ubuntu with the glibc 2.39 floor). Native Windows
  and physical USB qualification remain pending.

See `evidence/colorway-2026-11-13.json`.

## Active labels, colored controls, Developer Access and Bootstrap inclusion

- Mode labels/SVGs now describe the active theme; the tooltip names the switch.
  Connection has mint/teal backing and yellow/coral/blue/green inputs. An actual
  egui dropdown test covers inherited popup material/text in both themes.
- Nine Rust checks cover the existing readiness/monitor behavior, real popup
  styling and exactly five click releases followed by an 800 ms pause. Four,
  six, slow and already-consumed gestures do not open Developer Access.
- 98 existing Python checks still pass. The additional Developer Access verifier
  constructs the real shared Qt portal with fixture accounts and blocked vault/
  network calls, checks its authentication gate, masked password, Lite-only local
  state and vault namespace, and verifies one-child activation and launch errors.
- The main GUI/build backend remains unchanged. At the user's explicit request,
  shared Bootstrap/release inventory code now includes Lite and future public
  files using tracked checkout paths or a generated release manifest. Legacy ZIP
  fallback includes Lite while rejecting its runtime/build scratch. Installer,
  release-source and main runtime checks use disposable fixtures only.
- Both launchers are rebuilt. Native Windows and physical USB qualification
  remain pending; the existing release is updated in place as requested.

See `evidence/access-2026-11-13.json` for the exact checks, hashes and captures.

## Compact layout, themes, source-folder links and logging

The current launchers include a compact header and action row, separate bordered
Status/USB Port containers, expanded monitor height and Connection-owned serial
send controls. Promotional banners/footer are removed. Light is the launch
default; the SVG mode button changes the complete palette without reloading fonts.
Source filename links launch the original folder's native file manager on a
background thread. Preview never launches a file manager.

- **98 hardware-free Python checks pass:** 48 base integration checks plus the
  existing 25 preparation and 25 history/search/readiness checks. New coverage
  verifies padding preservation when removing decorative marks and delivery of
  original and legacy operation-owned progress identities to Rust.
- **Seven Rust regressions pass:** existing readiness/query/540-frame layout
  coverage, progress-row replacement with preserved diagnostics, theme switching,
  actual monospaced table-column alignment, contrast of every log tone in both
  palettes, literal directory arguments and missing-folder reporting. The monitor
  must use its available height, with no reserved empty footer below it.
- Both launchers rebuild with locked dependencies; strict Clippy, formatting,
  Python syntax and shell syntax pass. Ubuntu x64 retains the glibc 2.39 floor;
  Windows x64 is a cross-build with its dedicated icon and GUI subsystem.
- Actual software-OpenGL captures on an owned Xvfb display cover Light/Dark,
  compact Light/Dark, Serial Light/Dark, source filename links, recent sketches,
  recent boards and Resources in both palettes. Examples are synthetic; no
  Python worker, settings, device or native file manager is accessed by preview.

See `evidence/interface-2026-11-13.json` and its referenced logs. Original
application files remain unchanged. The earlier real Uno/Nano build and reuse
qualification remains the compiler checkpoint; this change does not alter build
or upload decisions. Native Windows/file-manager interaction, Wayland and physical
USB/serial qualification remain pending.

## History, search and monitor follow-up

This checkpoint updates only `LITE-MODE`. Both supplied native executables are
rebuilt for the GUI changes; earlier checkpoints below retain their own hashes.

- **95 hardware-free Python checks pass:** 45 existing integration checks,
  25 preparation regressions and 25 new history/search/readiness checks. The new
  coverage includes 10-sketch/5-board limits, recent-first deduplication, original
  source paths, fresh-process persistence, private settings locks, missing-folder
  pruning, exact/multiple-field/typo search, revision invalidation, library ranking
  and rejection of missing boards/ports before package preparation.
- **Three Rust regressions pass:** action readiness, stale-query rejection and
  actual egui monitor layout over 540 streaming frames. Two monitor widths
  (350/778 logical pixels, covering compact and wide control rows) and
  three display scales cover long lines, partial chunks, tabs and Unicode.
  Viewports and row heights remain fixed; text stays at the left edge and output
  does not change the horizontal scroll position. No native window or Python
  worker is started by these checks. Locked strict Clippy and formatting pass.
- **Real compiler qualification:** Uno builds succeed initially, unchanged and
  after a source edit. Only the sketch object recompiles after that edit. A Nano
  build uses a distinct workspace and preserves the Uno firmware bytes. Initial
  preparation/build took 4.76 seconds; unchanged/edit and Nano actions took
  approximately 1.38–1.44 seconds on this host with compatible main packages.
- **Nine actual backend reuse decisions pass** with only the final device
  boundary mocked. Returning to either board reuses its certified output. Source
  changes reject reuse for both boards; corrupt Uno firmware rejects Uno reuse
  while Nano remains reusable. Restoring certified bytes permits reuse again,
  and Clean forces compilation on the next Upload. Lite enables automatic reuse
  on every Upload even when the main action previously cleared its flag.
- **Six actual GUI captures pass** on an owned Xvfb/software-OpenGL display:
  normal, compact, Serial, recent sketches, recent boards and compact Resources.
  Preview paths are explicitly synthetic. The normal capture updates
  `assets/preview.png`; captures are in `temp/lite-followup-*.png`.
- **Rebuilt launchers:** Ubuntu x64 retains the glibc 2.39 floor. Windows x64
  cross-compiles with its dedicated icon resource and Windows GUI subsystem;
  imported DLLs are Windows system libraries. Native Windows execution and all
  physical USB/serial qualification remain pending.

See `evidence/workbench-2026-11-13.json` and its referenced verification logs and
compiler record. No physical port was opened or firmware uploaded. Original
application files, sketches and protected caches/journals were not modified.

## Automatic preparation follow-up

The original 43-check checkpoint below remains the initial implementation
record. The missing optional AVR uploader reported by the user is now covered
by automatic preparation before both Compile and Upload. This follow-up changes
only Lite's Python tools, checks and documentation; the native GUI executables
and all original application source remain unchanged.

- **45 base integration checks and 25 preparation regressions pass.** The latter
  use owned fake packages, prevent all downloads and mock device operations.
  Coverage includes optional uploader dependencies, main-store byte preservation,
  independent copies, host/version rejection, no legacy metadata writes,
  interrupted-copy exclusion, download-only-missing behavior, cancellation,
  failed preparation and exactly-once Upload handoff.
- A clean private Uno fixture reused five compatible packages from the main
  app: atmelavr 5.3.0, SCons 4.41101.0, AVR GCC 1.70300.191015, Arduino AVR 5.4.0,
  and avrdude 1.60300.200527. No package download was needed. The actual main
  store was guarded against Python mutations during the copy.
- Real compilation and an unchanged repeat succeed. A source edit retains
  framework objects and rebuilds only the sketch object. The captured first run
  including reuse took about 4.7 seconds; unchanged/edit actions including the
  automatic dependency check took about 1.4 seconds on this host.
- The real offline SCons uploader recipe resolves avrdude with its matching
  configuration after preparation. Serial enumeration is mocked empty and
  `Serial.open` is refused in that child. The final Upload callback is mocked
  and verified to run once, so this does not flash a connected board.
- Locked Rust check/Clippy still pass. No Rust or GUI behavior changed, so the
  existing executable hashes and rendering evidence stand. Native Windows and
  physical USB qualification remain pending.

See `evidence/automatic-preparation-2026-11-13.json`,
`evidence/preparation-verification.txt` and the uploader recipe/qualification
logs recorded alongside it. The recipe record omits the inherited environment.
The fake-copy fixture can emit a harmless `xdg-user-dir` diagnostic because its
private XDG path contains spaces; the checks complete without device or network
access. This is separate from native Windows evidence.

All implementation writes are confined to `LITE-MODE`. This work did not edit
the main application's files. Concurrent unrelated changes in the parent
checkout were left untouched. No physical port was opened, firmware uploaded,
reset waveform run, original sketch altered or original cache/journal cleaned.

## Completed locally

- **43 hardware-free Python integration checks:** root source capture and
  deletion, source preservation, exact board catalog search, empty initial
  selection, delegation of all three actions, reset-free baud change, serial
  send/connection dispatch, operation/catalog guards, literal command allowlist,
  bounded protocol, Unicode preservation, real Clean on disposable owned state,
  AI-history preservation, private settings, Python child startup, original-file
  write refusal, real handshake, exact command acknowledgements, malformed JSON
  and graceful shutdown. OS fixtures admit explicit Ubuntu 24.04 and reject
  Fedora/ID_LIKE, malformed releases, macOS and Windows ARM64.
- **Rust:** locked native check, strict Clippy across all local targets, format
  check and release builds pass. Windows x64 GNU cross-compilation passes with
  the dedicated multi-size icon resource and Windows GUI subsystem. It imports
  Windows system DLLs, without an additional MinGW runtime DLL requirement.
- **Rendered GUI:** actual eframe/Glow rendering through an owned Xvfb display
  and software OpenGL, without starting Python or touching settings/hardware.
  Captured normal 1140×800, compact 700×560, Serial and Resources views, including
  the Resources window on the compact viewport. Resources
  stays in the primary row, and compact monitor status/controls have separate
  rows. Captures are retained in `temp/lite-*.png`; `assets/preview.png` is the
  normal preview. The preview labels itself and supplies no fake device state.
- **Real tool preparation and compilation:** a private `atmelavr:uno / arduino`
  fixture downloaded its toolchain, produced `firmware.hex`, and passed the
  backend's output certificate. Subsequent unchanged builds compiled no
  objects. A source edit retained framework objects, either rebuilding the
  sketch object or reusing that exact object's byte-verified shared cache.
  Warm builds took approximately 0.85–0.90 seconds on this host. Port enumeration
  was mocked empty throughout. First-run compiler time is not represented by
  those warm timings.
- **Real Library Resources:** searched the registry for the exact
  `bblanchon/ArduinoJson` package, installed version `7.4.3` in the qualification
  fixture and confirmed `ArduinoJson.h` is present. This did not populate the
  normal user's Lite package store or the main app's library store.
- **Launchers:** native Ubuntu x64 ELF and Windows x64 PE executables are supplied
  at this folder's root. The executable shell launcher passed all five preview
  runs on the private display. The Ubuntu executable is linked with a glibc 2.39 floor,
  rather than the development host's 2.43; its required symbols were inspected.
  The shell launcher passes `bash -n`. Native startup from a file manager has not
  been independently exercised.

The first real compile exposed an asynchronous catalog refresh changing target
metadata before certification. Its refusal was retained as a development result;
Lite now holds operation readiness until catalog refresh settles. Repeated final
builds and the catalog-ownership regression pass. Main backend source is unchanged.

The record in `evidence/2026-11-13.json` includes artifact hashes, source hashes,
the copied backend's source manifest, compiler receipts and library evidence.
Large downloaded build toolchains and generated Cargo output are development
scratch, not part of the application source or launch bundle.

## Still unqualified

- Native Windows 10/11 startup, input, dialogs, scaling, driver behavior and USB.
- Native Ubuntu 24.04 and Ubuntu ARM64 execution, despite the explicit host policy
  and the x64 executable's compatible glibc floor.
- Wayland interaction and mixed-monitor/DPI behavior.
- Physical upload/restart, serial traffic and driver transients on either OS.
- All-board toolchain coverage. The real compiler fixtures cover AVR Uno and
  Nano; the broader catalog supplies identities, not per-board qualification.

These are platform/hardware evidence limits, not claims that the Windows
cross-build or a virtual display constitutes native desktop or USB testing.
