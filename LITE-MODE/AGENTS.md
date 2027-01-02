# Lite development

`src/restore.rs` downloads Main again when its files are gone, before Bootstrap: absent files only,
never in a Git checkout or with `MCU_FLASH_GUI_SKIP_UPDATES=1`.
First launches use the main Bootstrap's `--lite` route, returning with
`--from-bootstrap`; additional owned sketch windows retain that marker. Prefer
the main prepared Python environment, especially Windows env/ over src/_python.
Discover the main native manifests and configured downloaded libraries read-only
before redirecting the environment. Exact bundled/native definitions survive
unresolved refresh rows; never restore an invalid default board selection.
List each build target once: `one_row_per_target` merges the bundled list with
downloaded copies, rows carry platform/MCU/ID, and saved names resolve through
`canonical()`, which never guesses from a name alone.
Resources Boards lists downloaded definitions, while Libraries inventories both
products' installed/downloaded libraries and framework samples. Keep bounded
sample reads, ZIP viewing without extraction, opaque file IDs, cancellable latest
disk scans and batched protocol output. The native read-only viewer caches syntax
and Unicode find data and virtualizes file/package rows; do not launch WebEngine
or mix PyQt5 with PySide6. Main and Lite use one physical native package store;
prepared builds are concurrent readers and only package changes take its writer
gate. Verify tools/verify_shared_store.py, tools/verify_resources.py, main
package_jobs and direct/verify_lite_launch.py as well as the existing checks.

All implementation and documentation changes for Lite belong in this directory.
Keep the main build backend, runtime, user sketches and protected caches unchanged.
Explicitly requested shared Developer Access/Bootstrap GUI fixes belong in their
main application sources. The user authorized shared Bootstrap/release ownership,
the single package store, cross-product coordination and duplicate cleanup in
the relevant main modules plus their guidance.
Public files must enter future installs automatically through Git/release manifests. This is a separate Rust application, not the desktop migration.

The GUI uses egui/eframe, paper/charcoal palettes, heavy ink outlines, hard offset
shadows and original SVG assets. Never add decorative emoji or icon fonts.
Lite admits the Linux systems that the main app admits (`src/modules/ubuntu_release.py`: Ubuntu, Linux Mint,
Pop!_OS, Fedora) and Windows 10/11 x64; never keep a second list here. Keep native host claims
separate from cross-compilation and physical USB verification.

Center Secret Keys using the outer size of the frame being drawn, including its
title and borders. Keep the unlocked window movable and resizable after the
animation. Verify the painted frame in the Secret Keys Rust fixture.

Python is a headless tool worker over bounded JSON lines on stdio. Never expose
arbitrary module names, methods, commands or shell strings over that protocol.
The terminal (`src/terminal.rs`) stays outside it: `alacritty_terminal` runs each session's shell
from the Rust window, in the open sketch's folder. It is not the main app's xterm.js: Lite draws the cells itself.
Cells are whole pixels, and `src/glyphs.rs` draws box lines, blocks and Braille into them; a font leaves gaps. Tell a
shell its new size only once the pane rests (`Session::fit`), or ConPTY doubles lines. Load the computer's fonts only
when a letter is missing. Before a shell starts, `forget_dead_server` removes OpenCode's note of a server that is
gone, as Main does, or an `opencode` typed there waits 5 seconds. Animate with `ui::spinner`, never
`egui::Spinner`: that one redraws without a pause, which costs several cores where the processor draws.
Reuse the main backend from a private source snapshot. Changes to the original
backend should be adopted on the next worker start; do not fork its build logic.
The snapshot is not the app folder: a main module that finds the app from its own file sees the state
folder in Lite. `child_setup()` points each such module at the main app, `private_python_guard` included:
it decides whether esptool may start, so without that Linux refuses every wired ESP32 upload. Redirect a
new one there and check it in `tools/verify_upload.py`; never loosen the guard, which must go on refusing
any other Python.
Private settings, source snapshots and build state live in Lite's own
per-user state directory. Clean must operate only there. Packages use the shared
main native core. Only the Code editor's Save and an AI edit's Reject change an original sketch:
`source_save` writes one listed file the window opened, through `writable_here`, and
only when the disk still holds the bytes the text was edited from (`base`, a SHA-256).
`source_open` and `source_save` are the two commands accepted during a build, which
reads its own copy. Everything else reads original folders. Use one idle worker
poll for the open sketch's root sources. Compare metadata for idle checks and
publish only changed copies and an in-place file list update. Recheck sketch
ownership and operation state after the read. Capture actual bytes before tool
preparation and again in final backend target resolution, after preparation
and before firmware reuse. Verify file membership and bytes across each capture.
Freeze the private copies through the build or write and resume idle refresh
after the operation. Verify external saves and certified reuse with hardware-free
fixtures.

Compile/Upload automatically prepare the exact selected board's build and upload
dependencies, including optional uploaders. Capture the main native tool store
before redirecting Lite's environment. Use compatible installed packages directly
from that physical core; install missing dependencies once under its writer gate.
Dry readiness checks and builds use concurrent reader leases. Preserve canonical
physical-core coordination and legacy event-root markers. Never synthesize
missing legacy metadata during discovery. Lite's Windows aliases point to the
shared core without repointing the main app's aliases. Stop/failure during
preparation must prevent the pending action; successful handoff occurs once.

Consolidate old Lite stores only under engine/worker/package guards. Compare full
inventories and bytes before deleting duplicates; move unique packages, preserve
differing contents side by side and independently verify cross-drive staged copies
before removing their source. Preserve settings, projects, recovery history and
unknown files. Each package's file progress updates one row. Lite preflight needs
headless/portal dependencies, not WebEngine or LLVM; reuse an owned installed
runtime safely even when its older launcher cannot parse --lite. Consolidation
runs off the protocol thread; retain a startup sketch and the last board through
busy catalog/cleanup work and dispatch it only once the worker is idle.
That cleanup and a catalog refresh are Lite's own start (`starting_up()`): Stop is
off with a reason, and closing the window is allowed and cancels it safely. Stop
stays available for preparation the user started.

Reuse the main history helpers against Lite's settings and private settings lock:
10 original sketch paths and 5 exact board names, bumped first without duplicates.
Never save staged source paths as recent projects. Keep board search indexed by
catalog revision, bound results, rank exact matches first and label typo matches.

Arduino Compile needs a sketch and valid board/framework. Upload also needs a selected
connected port. Disable actions in Rust and recheck in Python before preparation
and handoff. Enable the main backend's certified Skip Compile on every Upload,
without a checkbox; never bypass its source/dependency/output validation or merge
the exact-board/framework workspaces. Keep monitor rows and viewports fixed,
scrollbars reserved and widths stable while streaming. Preserve user scrollback.
Board selection uses the main catalog's default platform/framework automatically;
do not expose a framework dropdown or apply old Lite framework overrides.

Recognize MicroPython through Main's sketch validator and stage its root sources
with the same read-only original and byte checks. Its board picker lists only
Main's MicroPython boards (`micropython_backend.boards()`, tagged with firmware IDs);
Compile and REPL Upload need one, and Upload a claimed, connected port. Reuse
Main's source compiler and uploader. Resources offers ESP-IDF only on request and
reuses Main's prepared SDK and receipt when its private runtime is available.
Resources has no Flash firmware action; the only firmware write is Main's Upload
fallback for a board that does not answer as a MicroPython REPL.

Several Lite windows may share one state directory. Each worker holds
workers/<pid>.lock for life and keeps scratch under sessions/<pid>; refresh the
backend snapshot under engine.lock only when no other worker is alive (the
manifest is written last), serialize package changes with packages.lock and keep
one Developer Access portal (developer-access.lock). Claim sketches through the
backend's instance registry (one Lite window per sketch). Serial port claims also
read the main app's live instances and main reads Lite's: each product writes only
its own registry, and claims only try the other's lock so neither deadlocks.
The worker's `_watch_ports` thread reads the port list once a second and sends only
changes; it never opens a port, and there is no Refresh button.
The first selector keeps a port: a USB drop keeps the claim and Lite reselects
its returning port without connecting; only another port, No port or closing
releases it. Both hosts use the same claim code.
A Wi-Fi (OTA) port is an IP address from main's mDNS loop, which only `main()` starts
(fixtures never query the network). Upload over it takes ESP32/ESP8266 Arduino
sketches through main's `ota_upload`; its confirm and password questions become
`question` events answered by the `answer` command, accepted while busy. Connect
opens main's TCP monitor on port 5000; the Rust UI disables the baud for it.
Open sketch is the initial dialog on a launch without `--project` and offers the
last sketch no other window has open, opening nothing by itself. Parent Browse
to its Lite window and retain the path on cancel. The worker resolves and
validates folders or source-file paths. A different valid sketch launches an
independent window with its canonical folder as `--project`. Project, board and
Resources dialogs are modal: the top open dialog is egui's modal layer over a
dimmed backdrop, the board picker stays above
Resources and Escape closes the top one. Dialog action rows use `action_row()`;
a centered layout given a scrolling window's remaining height would spread its
buttons across it. Use `picker_window` for the full frame and title-bar budget.
The window has no system title bar, by the owner's wish: `src/frame.rs` makes the header its handle (drag, double click),
draws its three buttons and its rim, and resizes it at the edges. The window is transparent for its round corners, with an
opaque one as the fallback. Dialogs stand below the header (`dialog_bounds`) wherever the window is tall enough, and an
area above the modal layer keeps the header's buttons and handle working while one is open. After StartDrag or
BeginResize the window manager owns the pointer, so `raw_input_hook` sends egui the release it never sees.
A maximized window takes no size command, not even a smallest size: winit counts no frame for it, so Windows would leave it
smaller than its screen. `fit_viewport` waits until the window is restored. X11 drops a maximized start, so the first frame asks
once more (`start_maximized`).
**AI edits wait for Accept or Reject** (owner, December 28: "without the AI History and just simply the AI Snackbar below and
nothing more and it must work just like on main"). `python/review.py` runs Main's `AIReviewManager` and
`AIEditWatcher._scan_project` as they are, with the journal in Lite's `state/reviews/`; change the counting or the rules in
Main, never here. `src/review.rs` is the bar and `Mark` in `src/code.rs` the lines: added green, changed blue, and removed
lines in rows of their own between the text's rows (`with_gaps`). Accept takes the change at the cursor (1/3, 2/3), Reject the
rest of the file; Compile, Upload and Save to Cloud wait for it, in Rust and in the worker. Edits are reviewed only while the
terminal has a shell (`review_watch`): a save from the user's usual editor otherwise loads by itself, as before. A decision
never takes the keyboard from the terminal and never drops unsaved text without a question. Add no history, Undo of a
decision, Auto Mode or list of sessions.
**Preview** in the Code editor shows a `.md` file as a page (`src/markdown.rs`, pulldown-cmark): only blocks in view are laid
out, pictures and HTML are never loaded, a link opens a file of the sketch or the browser, and Find goes back to the text.
A Linux port this account may not open asks through the `question` event and runs Main's `serial_access_command`.
Open sketch looks like the setup windows, by the owner's wish: `frameless_picker_window` gives it no title bar and
`FRAMELESS_RADIUS` corners, any empty part drags it, its edges resize it, and Close sits at its bottom right.
Open sketch's Cloud tab (`python/cloud.py`) runs the main app's `CloudSketchService` on its
own thread, one request at a time, each answered by one `cloud` event; `cloud:open` sends the
downloaded folder through the ordinary `project` path. Its source root is the main app's
download folder (the engine snapshot names a private one), and only that thread may write
there, inside `isolation.writable_here`. Open downloads a missing copy and pulls the newest
revision only into a copy whose sources match its link and no other window has open. Save to
Cloud uploads the original folder and never writes a link into it.
Open sketch and Resources share `DIALOG_SIZE`. Resources shows the list on the left
and the sample code beside it from 760x430 points, else one scrolling column; keep
column widths whole points so no scrollbar appears with nothing to scroll.
Recent boards and Recent sketches are `menu_button`s as wide as their field; the board
picker repeats no recent boards.
Scroll board results and recent sketches below fixed path/search and action
controls. Reset the sent query on every edit; a regular search can highlight its
first candidate without applying a target until confirmation.

`src/preferences.rs` keeps how the window was left in the state folder's
`window.json`: theme, size, maximized, monitor tab, Follow, line ending, speeds and
board. Apply it before the first frame, write it atomically once it has settled,
repair every value, and never read or write it in previews or tests. The worker
reads only the two speeds and reselects the board through the `restore` flag; a
port is never restored. Light is the first default; the SVG Light/Dark button
changes visuals without reinitializing fonts, logs or selections. Keep Status and USB Port in separate
fixed-height containers.
The mode label/icon describe the active theme; its tooltip names the switch.
One color role each: yellow = primary action or selected tab, coral = Stop,
Disconnect and errors, everything else the shared surface with an ink outline.
Fields, combos and menus use the global theme; never give one control its own
accent fill. Raised buttons come from `button()` and tabs from `tab()`.
Keep Stop present in every state and use worker `stop_state` authority for its
enablement/tooltip. Pack whole button scopes before painting; wrapping a scope
after custom children are drawn leaves controls outside the row. Apply native DPI
once, refit on monitor changes, and keep narrow Monitor/Sketch & Connection views.
Reserve solid scrollbar gutters and card-shadow clearance. Short monitor layouts
and project/board/Resources windows scroll without shrinking saved fonts or logs.
Board rows match the main picker: 48 logical pixels, left-aligned title/subtitle,
full-width hit areas and bounded truncation with tooltips.
Click selects a candidate; Select Board, Enter or double-click confirms, arrows
navigate and Escape cancels. Preserve the configured target until confirmation.
Verify compact and wide windows at 100/125/150/175/200 percent.
Five completed logo clicks and an 800 ms pause open the existing main Developer
Access portal in an owned helper. Keep its authentication gate, Lite-only cache
and credential namespace, single-window activation and graceful closing. Count ordered pointer releases
once per frame, including batched events and layout retries. Wait for the helper's
ready acknowledgement before the exact-PID Windows foreground permission handoff.
On Windows explicitly launch the helper with SW_SHOWNOACTIVATE as well as
CREATE_NO_WINDOW, overriding the borrowed backend's SW_HIDE startup hook. Ready
requires actual native window visibility. Dispatch activation only after a
successful foreground grant and preserve maximized state on repeat gestures.
Validate an owned descendant when Windows venv Python redirects;
never grant ASFW_ANY or take focus from another app. Close accepted standalone
portals cleanly; their daemon command reader must not hold a buffered stdin lock. Never
launch the real portal, accounts, vault or network in fixtures; use the real UI
with injected fixture services through tools/verify_developer.py. Its subprocess
fixture exercises the real helper entry point and literal activation/close;
native display is allowed only on isolated Actions runners. Keep the Windows
workflow and evidence distinct from Windows 11 and physical USB qualification.
Library registry searches use only python/registry.py's fixed endpoint through
the cancellable owned tool runner, with a 30-second absolute budget and bounded
metadata. Serialize Stop with result/success publication and compile/upload
handoff. Assign Windows children suspended to the shared owned Job helper;
reserve POSIX leader identity until group retirement. Never use unverified PID
taskkill or retire another process. Check silent/dripping/exited-parent cases.
Avoid promotional banners, footer slogans and unused
monitor reservations. Serial send controls and the upload speed stay in Connection;
the monitor baud belongs to the Serial monitor's status row.
**Show in folder** opens the original source directory via the native file
manager off the GUI thread, with errors reported in Lite. Preview must never
launch it. Honor operation-owned progress keys without replacing diagnostics;
removing decorative marks must retain boxed-table padding.

Use `cargo check --locked`, `cargo clippy --locked --all-targets -- -D warnings`
and `cargo test --locked`, plus `python -B tools/verify.py`,
`tools/verify_preparation.py`, `tools/verify_shared_store.py`, `tools/verify_upload.py` and
`tools/verify_history_search.py` for behavior changes. The Rust checks render streaming monitors without a native window.
The verifiers use owned
temporary fixtures; never compile, clean, download into, or probe live projects
or attach real serial devices during verification. Save evidence in `evidence/`
and scratch/captures in `temp/`.
`tools/verify_layout.py` renders synthetic previews on its own Xvfb display or
isolated Windows Actions only. Add small/short/portrait captures and distinguish
native renderer evidence at host DPI from the 100–200% simulated widget matrix.
