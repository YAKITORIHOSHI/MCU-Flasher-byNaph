---
name: lite-workbench
description: Maintain remembered window state, one row per board, two-column Resources, start-up Stop rules, idle refresh of open Lite sketches, verified source bytes after tool setup, fitted pickers, owned folder browsing, validated sketch windows, active-theme labels, Developer Access, history/search and board-specific tool/build reuse.
---

# Lite workbench

Read this directory's AGENTS.md, README.md and VERIFICATION.md. Work only inside
LITE-MODE; main application instructions about updating parent documentation and
skills do not authorize unrelated original-file edits. The user explicitly approved
shared Bootstrap/release source inventories and their guidance; keep the main
GUI, firmware backend and protected state unchanged.

Keep Rust as the GUI owner. Reuse the headless Python backend through its private
snapshot and bounded literal-command JSON protocol. Do not add arbitrary RPC
dispatch, shared settings or writes into original projects/runtimes. Native
Windows short paths must stay in Lite's own state-hashed namespace; never invoke
legacy alias cleanup or rewrite a user's global PlatformIO config.

Use neobrutalist paper/charcoal bases with yellow/coral accents, Montserrat headings, hard black
outlines/shadows and dedicated SVG actions. Preserve selectable output, virtual
log rows, independent monitor histories, compact row separation and reachable
Resources. No decorative emoji or icon fonts. Keep preview mode hardware-free.
Fix row heights and monitor viewport bounds, reserve both scrollbars and retain
content widths through streaming; Follow must preserve manual scrollback.
Lite reopens as it was left (`src/preferences.rs`, `window.json`); switch the complete
palette without reloading fonts or losing logs/selections. Status and USB Port own separate fixed-height frames.
Theme labels and SVGs describe the active mode; tooltips describe the switch.
Give each color one role: yellow primary/selected, coral stop/error, surface
for everything else. Cards, fields and menus share one surface and outline;
SVG icons are white strokes tinted with the button's ink.
Use exactly five logo click releases plus an 800 ms pause for Developer Access.
Reuse the main portal and security service in a separate owned helper, with
Lite-only cache/vault namespaces. Keep one portal per worker and never terminate
a portal that vetoes closing. Fixtures inject services, vault and network mocks;
tools/verify_developer.py constructs and renders the actual shared login UI.
Give monitor output the remaining height; avoid slogans and unused footer space.
Follow and the monitor options sit in one row at the monitor's bottom-left, sized by
`monitor_options_height` from the build tab's three labels so neither tab moves the
output; Clear/Copy stay beside the tabs. The port ComboBox height fits every port
(`port_list_height`). A sketch opened in an occupied window calls the engine's
`_release_hardware_for_new_sketch` (no board, no port, no DTR/RTS change).
Keep serial send and the upload speed in Connection and the monitor baud in the
Serial monitor. Resources puts sample code beside its list when there is room. Source-name links open only the original source
folder through a background native file-manager call; never launch it in preview.
Replace producer-owned progress rows, preserve diagnostics and operation history,
and keep table padding intact while removing generated decorative marks.

Keep recent original sketch paths (10) and exact board names (5) in Lite's
private settings using the main history helpers and a private settings lock.
Search multiple fields through a revision-keyed index; rank exact IDs/names
first, bound results and label closest matches. Reject stale query responses.
Reset the sent query when the user edits the search. Keep the board search,
count and actions outside its scrollable results. Open sketch is as large as
Resources and keeps the path and actions above the recent list. Parent the system chooser
to Lite and validate source paths in the worker before starting another window.

Dispatch builds only after catalog completion and exact command acknowledgement.
Lite's own start never offers Stop and lets the window close; list each build
target once and never guess a saved board from its name alone.
Automatically resolve the selected platform's upload-target requirements even for
initial compilation, including optional uploader packages. Reuse compatible main
packages with independent native copies and byte verification; the source store
and its metadata stay read only. Publish only complete copies, stage outside
installed package directories, and download only unresolved requirements. Hold
target/action ownership through preparation and hand off once; Stop and failures
must prevent an upload, never cause retries of a device operation.
Poll only the open sketch's root sources while idle. Read outside the command
lock and recheck ownership before staging. Publish an in-place file list update
without replacing the sketch selection. Before Compile or Upload, capture saved
bytes before preparation and again through final backend target resolution.
Check membership and bytes even when timestamps are unchanged. Defer idle
staging while the backend owns the build or write. Clean calls the existing
backend against private state and device writes retain the main backend's
guards and source/output certification.
Compile needs a sketch and valid board/framework; Upload also requires a selected
connected port. Gate the Rust controls and recheck in Python before preparation
and handoff. Enable certified Skip Compile for every Upload automatically,
including after Clean clears its flag. Reuse only the main backend's verified
exact-board/framework workspace; source changes or invalid firmware force a build.
A Wi-Fi (OTA) port is an IP address from main's mDNS loop, which only `main()` starts
(fixtures never query the network). Upload over it takes ESP32/ESP8266 Arduino
sketches through main's `ota_upload`; its confirm and password questions become
`question` events answered by the `answer` command, accepted while busy. Connect
opens main's TCP monitor on port 5000; the Rust UI disables the baud for it.
A MicroPython sketch uploads over a Wi-Fi port through main's WebREPL upload; its
password question carries `webrepl` and is titled WebREPL. Clean runs main's
`clean_cache` for both languages, on Lite's private copy only.
The Serial monitor renders ANSI SGR through `src/ansi.rs` (theme-toned system
colors, 256 and 24-bit colors, styles), hides other escapes, empties on a device
screen clear, and keeps escapes out of Copy and column widths. The product is
named MCU Lite; the executables keep their file names (WINDOWS.exe, UBUNTU,
UBUNTU_ARM64) and the desktop ID dev.naph.mcuflasher.lite.

Run the scoped verifier with a private interpreter and without display variables,
including tools/verify_preparation.py for external saves during idle, preparation
and Upload, missing-uploader, reuse and cancellation, and
tools/verify_history_search.py for history/search/readiness.
tools/verify_upload.py starts the backend copy in a small app folder with a Python of its own:
an ESP upload must take the main app's Python there and refuse every other one. A backend call
that a check replaces with a mock proves nothing about what that call does in the copy.
Run cargo test for streaming monitor geometry and readiness/query regressions.
Use the real offline uploader recipe with serial opens refused;
mock the final upload callback rather than touching a connected board.
plus locked Rust checks, strict Clippy and formatting. Real compiler qualification
is opt-in through tools/qualify_compile.py in an owned fixture with mocked ports;
qualify two actual board builds and intercept only the final device boundary for
saved-build, source-change, corruption and Clean decisions.
Retain exact evidence and unresolved native Windows/Ubuntu/USB gates. Run all
necessary build/render checks before retiring large generated scratch folders.
