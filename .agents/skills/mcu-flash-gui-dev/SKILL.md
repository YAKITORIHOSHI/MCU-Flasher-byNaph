---
name: mcu-flash-gui-dev
description: "Maintain unplug-safe serial ports, one row per board, the AI Assistant's agent list (one-click start, Uninstall, disclaimer panel), per-session AI Changes and reverts of AI edits, the Windows Start menu entry, logs that keep following through resizes, Windows Bootstrap with monitored CH34x, CP210x INF setup and accurate Node.js progress, expandable notification and device cards, skills for every installed assistant, compile-only code checks, Lite's remembered window, fitted Lite pickers, owned folder browsing, validated sketch routing, aligned ticket dashboards, SMB-safe saves and release packaging, automatic Lite board targets, Lite's Cloud tab and Logs on every port, readable Auto-Save fields, safe renderer lifetimes, console-free Bootstrap and one shared main/Lite tool store, conservative duplicate cleanup, compact progress, Bootstrap preparation, installed resources, native sample viewing and laptop Developer Access. Maintain multi-window Lite with serial ports shared safely with the main app, modal Lite dialogs, responsive Lite controls, visible Stop, native Windows Developer Access and modeless portals alongside MCU Flasher's shipping PySide6 GUI, native keyboard ownership, overload/include/library navigation, glass popovers and menus with snapshot entrance motion, compact tab reveal, pairing and atomic saves, Developer Access draft creation and cross-device ticket deletion, persistent Ubuntu setup, forward-only source updates, complete nobuild uploads with monitor-captured restarts, passive serial monitoring, clickable self-closing terminals, GUI-thread stall profiling, session-scoped AI review, restartable interface size, incremental source updates with visible progress, installed-file reuse and one update at a time, Ubuntu's Bootstrap window on first runs too, quick Bootstrap with first-compile board tools, updates without questions, toolbar group spacing and platform verification. Retire project sessions before Ghost Sketch Save and keep Windows helper, UNC and Bootstrap lifetimes bounded. Present native POSIX Assistant frames and terminal interactions. Prepare Windows Python, Cloud sign-in and MicroPython toolchains, with live Assistant setup status and sizing."
---

# MCU Flash GUI Development & Maintenance Skill

Export for Android stays hidden (`ANDROID_EXPORT_VISIBLE` in `main/qt/toolbar.py`) until the
Android app, kept out of the repository, is ready. When shown, it is in the toolbar and Actions popup.
Wait for the editor save acknowledgement, take the existing operation slot and
package reader lease, and export only the certified Arduino `espressif32:esp32dev`
build. Treat port selection as independent. Follow `mcu-flasher-apk` for the
receipt and package contract.

**`upload_by_me/` is the owner's folder.** It holds the owner's own network-scan scripts
(`scan.ps1`, `find_esp32.py`). AI agents may read it, and never edit, move, rename, delete,
format or commit it. The app neither ships nor depends on it: Wi-Fi (OTA) boards are found
by `main/core/ota_network.py` over mDNS on every OS.

**No CI.** The owner removed the GitHub Actions workflows for good on 2026-11-27, and on
2026-12-25 one that had come back: nothing runs on push or pull request, so verify locally,
one verifier at a time, and never add a workflow back. Mentions of CI runs, runners or
`.yml` files below are history. What only those runners did stays unverified until tried on
a real machine: a GUI first launch under Xvfb, native Windows and ARM64 hosts, and the
`--native` modes, which still refuse to run outside an isolated Actions runner so that they
never open windows on a desktop.

Ghost Sketch publication handles SMB/GVfs refusing rename over an existing empty
folder: only EEXIST/ENOTEMPTY permits the POSIX fallback, after rechecking the
original directory identity. rmdir must refuse newly added contents; preserve a
replaced destination and the temporary original. Verify ghost_sketch on the
share and in native owned fixtures.

Save user sources through write_source_text. SMB/GVfs can write and atomically
replace files while rejecting chmod on the staged sibling. Ignore only explicit
unsupported-mode errors (ENOTSUP/ENOSYS or Windows ERROR_NOT_SUPPORTED); preserve
real permission/I/O/fsync/replace failures, expected-byte checks and exact model
acknowledgements. Verify real share writes, Auto-Save and AI reject/undo/redo in
owned fixtures; never modify live recovery journals.
Lite selects the main catalog's default platform/framework with its board. Keep
that framework internally for readiness/build identity; expose no framework
selector and ignore legacy Lite framework overrides without changing Main's
settings or resolution policy.


PageBackdrop owns its queued refresh timer, checks Shiboken native validity and
retires ancestor filters when the source view is destroyed. Bootstrap's legacy
console fallback catches only UnicodeEncodeError; its view parser accepts both
Unicode and ASCII stage rules without changing stage/progress capture groups.
Verify glass lifecycle and bootstrap_window in isolated fixtures; preserve the
complete native layout matrix and finite elapsed budgets.

Windows environment launchers insert a Python relay during Bootstrap restart.
Resume adoption accepts the direct parent or one native-snapshot-verified
python.exe/pythonw.exe relay whose parent owns the slot. Keep this dependency-free
before setup. Early child exit runs real slot cleanup; recovery creates an absent
slot exclusively and never overwrites an unrelated owner. Verify the real child
path on real Windows with Python 3.11/3.14 (its workflow is gone), with app_update fixtures locally.

## Icons

The owner's icon family: Main (`src/assets/mcu_icon.*`), Lite (`LITE-MODE/assets/lite.*`; `lite.svg` is the
window's logo) and the Simulator (`src/assets/simulator_icon.*`). `mcu_icon.svg`,
`lite-large.svg` and `simulator_icon.svg` are the full drawings, used from 128 px up; every smaller size in an `.ico` is a
drawing of its own, so take `icons.app_icon().pixmap(size)` and never scale the PNG down. `mcu_icon.png` stays the exact
256 px entry of the `.ico`, and `desktop/src-tauri/icons/icon.png` its copy (hashes in `audit/migration/icon-provenance.json`,
byte positions in `desktop/native-ui/src/workspace_icon.rs`). After a change rebuild Lite's three programs and, on Windows,
`LAUNCHER/WINDOWS.exe`. Windows keeps the picture it first drew for a file name, so Start menu entries name a local copy
called after its contents (`start_menu.local_icon`). Verify with `verify_ubuntu_launcher.py`, `verify_start_menu.py`,
`verify_controls.py` and `verify_monitor_matrix.py`.

## December 29: AI review and history across sketches, one sign per changed line

**One sketch's AI history never shows in another** (owner: "I generate a new ghost sketch using 'This Window' and the
Assistant History were still present, remove it"). The editor page outlives the sketch, so it has to be told:
`AIReviewManager.bind_project` calls `project_bound_callback` -> `signals.ai_project_bound` -> `window.resetAiReviewForProject`,
for every way a sketch takes the window (Ghost Sketch, open, rename, Cloud, a saved Ghost). The refactor that dropped this
call left the old bar up with an Undo AI that had nothing to undo. Binding the *same* sketch again keeps Undo and Redo; its AI Changes
cards and an undecided review come back whenever it is opened. A confirmed Cloud pull calls `forget_decisions`: Undo AI
would write older text over the pulled files. The reset must not unlock the editor while `__mcuGhostReadOnly` exists: that
lock belongs to the Ghost Sketch's save. An edit the AI takes back itself goes `ai_edit_cancelled` -> `signals.ai_review_cancelled` ->
`onAiReviewCancelled`, which closes the bar and reads the file into its tab again.

**Unsaved text never goes over an AI edit it does not hold** (owner's second report: the review counted the AI's lines while
the editor still showed the empty sketch). The tab was marked as changed with only the starter in it, the assistant pressed
Compile, and Compile's save put the starter over the AI's file.
- `MCUWebBackendAPI.save_file` refuses with `conflict: True` when the disk holds an AI edit, in review or not yet seen by the
  watcher (`AIEditWatcher.knows_text`), and the buffer does not come from that text. `note_editor_text` keeps a digest of the text
  each tab was loaded with. Whatever puts disk text into a tab without `read_file` must call it, and nothing may call
  `read_file` just to look: `findProjectSymbol` reads open tabs from their models. Files the app writes itself never block a save.
- `editor_saves.js` saves the other files, then reports the refused one. Compile and Upload save nothing while a review
  waits, because they are held anyway.
- Unsaved text equal to the file's text before the edit counts as unchanged, so the AI's code replaces it at once. Other unsaved
  text is a conflict: Accept takes the AI edit, Reject keeps the user's text in the tab, still unsaved, as in Lite.
- `_resolve_ai_edit` writes the AI's text on Accept when the file holds the earlier text again. `reloadActiveFileWithDiff` draws the
  recorded marks only on the AI's own text; any other text gets a line diff of its own.

**One sign per changed line** (owner: "Isn't the sign was too redundant there was already '+' on the other side and another one
on the front?"). `+`, `~` and `−` stand between the line number and the code (`linesDecorationsClassName`), those of removed lines
too (`removedSignLeft`). The glyph margin stays off, so the code no longer moves sideways when a review shows, and the original
text's hover is on the line number (`lineNumberHoverMessage`). Lite always had one sign; AI Changes has none.
Verify `verify_ai_sketch_switch.py` (real page, backend and watcher), `verify_ai_diff_colors.py`, `verify_editor_review_ui.py`,
`verify_controls.py`.

## December 28: the app's own title bars, AI CLI updates and uninstalls, administrator rights, new logos

**No system title bar on any window** (owner, December 27: "Time to get rid of this, make the MCU Flasher MAIN/LITE and
Simulator windows undecorated and make it app design aligned one for it respectively"). `main/qt/window_frame.py` is the
one place for Main and the Simulator:
- A main window is `class X(FramedWindow, QMainWindow)`: `self.setMenuWidget(frame_window(self, TitleBar(self)))` before it
  first shows, and `self.finish_frame()` as the last line of its `paintEvent`. `TitleBar.add(widget)` puts a control of the
  window on its left (Main's **Flavour** menu). A window with the app's logo in its toolbar passes `icon=False`, so the logo
  is there once (owner, December 30: "redundant image for all APPS"). `GlassWorkspace` leaves the scene to a window that has a `title_bar`.
- A dialog is `class X(FramedDialog, QDialog)` (`GlassDialog`, `PortalDialog` and `SheetDialog` already are). The bar comes
  in `setVisible(True)`, as the layout's menu bar, and the dialog grows by `DIALOG_BAR` so its content keeps its room: a
  window that sets its own size later (`secret_keys_window._bar`) must add it. A `FramelessWindowHint` dialog is left alone.
- `frame_message_boxes()` gives Qt's own QMessageBox and QInputDialog the bar. Every process with a QApplication of ours
  calls it once: Main, the package browser, the downloader, the Simulator and Lite's portal helper. System file choosers
  keep the system's look.
- Windows keeps the real frame styles (`_WindowsFrame`: WM_NCCALCSIZE, WM_NCHITTEST, HTMAXBUTTON), so snapping, Snap
  layouts, shadow, animation and Win+arrow stay Windows' own. Linux draws the frame (`_DrawnFrame`: translucent, radius 12,
  `startSystemMove` after 4 px so a double click still maximizes, `startSystemResize` at the edges).
A frameless window has no native borders to subtract, so half a monitor is now that much content: `pane_gutters` tightens
below 660, not 640. Verify `verify_window_frame.py` (it also fails on a new bare QDialog or QMainWindow class),
`verify_monitor_matrix.py` and `verify_secret_keys.py`. Lite draws its own in Rust: `LITE-MODE/src/frame.rs`.

**Lite's start and its AI edits** (owner, December 28: "LOOK HOW MCU LITE STARTS ON WINDOWS"; "maybe we can add the Accept
and Reject AI EDITS (Delete, Add, and Update) BUT without the AI History ... it must work just like on main that has 1/3 or
2/3 checking one by one"). A maximized winit window takes no size command on Windows, not even a smallest size. Lite's bar runs
this app's `AIReviewManager` and `AIEditWatcher._scan_project` through `LITE-MODE/python/review.py`: a change to them, to
`accept_one_change` or to the counting in `src/editor/index.html` reaches Lite too, so run `LITE-MODE/tools/verify.py` and
`cargo test` with it. The rest is in `LITE-MODE/AGENTS.md`.

**Hermes on Windows started slowly and typed on a second line.** Its client needs its background gateway, which the
assistant's Windows job killed with every session, so each start waited for a new one: `Agent.background` lets that agent's
children break away from the job (`breakaway=` in `windows_tool_session.py`). The supervisor's command line ends with `\r`
only; the `\n` of `\r\n` stayed in the console and landed in the agent's prompt.

**An AI CLI that updates itself starts again by itself** (`main/core/agent_updates.py`). `UpdateWatch` compares the program
before and after and reads its last output (`said_update`); while an updater still writes or runs, the session's end waits
for it (`ended`), so the job never kills a running update. The panel then restarts the same agent, at most once in 90 s
(`RestartLimit`), and shows the list only after a real exit.

**Uninstall finishes, and asks for administrator rights when a step needs them** (owner, December 27: "if an action needed a
lift of permission then don't hesitate to run on administrator permission - this also applies to all").
`agent_removal.remove` closes the agent's own programs (named in the question first), deletes past failures and past
260 characters (`_long`), tries again for a few seconds, and names the file and program that still hold it. npm and
Homebrew installs run that tool's own uninstall. `src/modules/elevation.py` is the only place that asks: one UAC or pkexec
question per action, only for programs in system folders, and it never deletes as administrator: `reclaim()` gives the files
back to the account and ends the processes, then the ordinary removal runs. A declined question is an answer, not an error.
OpenCode's repair uses the same. Verify `verify_agent_maintenance.py`, `verify_opencode_reinstall.py`, `verify_ai_agents.py`
and `verify_assistant_startup.py`; a real UAC prompt needs a Windows desktop.

**The assistant follows the look while it runs** (owner, December 28: "rework the Dark/Light mode of AI CLI container").
Nothing restarts for a theme switch any more. xterm tells a program that asked (mode 2031), so OpenCode and Claude switch
themselves. Codex reads the terminal's colors once, at its start, and prints exact ones, so `mcuFollowLook` in
`terminal_links.js` draws a block made for the other look as the same tint of this page (`mcuBlockColor`). It changes only
the drawing (`BufferLine.loadCell` while xterm draws its rows): the buffer keeps the program's colors, so switching back
shows them again. Pure black and white (QR codes) and vivid marks stay. A full-screen assistant's own page color shows the
glass instead. Only the assistant's two pages call it, never the project terminals. On Windows the page is another process:
`AIPanel._publish_look` writes `look.json` (colors, glass, place in the window) into the session's private folder and
`TerminalServer._watch_look` sends each change on. The Simulator uses the same panel and needs nothing of its own.

**A hidden panel keeps its assistant** (owner, December 28: "When I hide the Side Panel and AI was active, it just suddenly
crashes and gone missing"; the crash itself was never seen in a test). What could end a session behind a hidden panel is
closed: a project saved or renamed meanwhile starts it again on the next show (`_restart_when_shown`), a running assistant
whose window shows late is not given up (`_poll_tool_view`), the local WebSocket has no keepalive that a throttled page or a
sleeping computer could miss, and `AIPanel.release_input` takes the keyboard back before Qt hides the widgets. The Simulator
writes `crash.log` beside its `setup.log` (`main.py::_keep_crash_log`): ask for that file first when it closes by itself.

**OpenCode starts at once and on the first try** (owner, January 1: "The OpenCode really do takes time to start, but when I
call it on terminal it just starts just fine and fast"). OpenCode 2 keeps one background server behind all its windows and
notes it in `<XDG state>/opencode/service.json`. The panel's job (Linux: its supervisor) ends everything a session started,
that server too, and the next OpenCode waited 5 seconds for it. `opencode_npm.private_server` gives the panel's OpenCode a
server of its own (`--standalone`, only for OpenCode 2), and `opencode_repair.forget_dead_server` removes a note whose
server is gone, before and after every terminal of Main and before one of MCU Lite (`terminal.rs`). On Windows
`TerminalServer.prepare` makes OpenCode's files ready beside the page instead of before it, and .NET loads in a thread.
Nothing in the start has a short limit: a pane that is hidden or folded to nothing waits, a busy computer has 30 seconds to
show the view (`_NATIVE_VIEW_RETRIES`), and a start that failed while the workbench was hidden runs again when it comes back.
Measure a start against a plain terminal before and after a change: in a virtual machine the panel went from 8.5 to 3.6 s.
Verify with `verify_assistant_startup.py`, `verify_opencode_repair.py`, `verify_ubuntu_ai_panel.py`.

**The assistant's picture.** Light themes on a screen below 150% and computers without a graphics card use xterm's DOM
renderer. It draws rows from several places: all of them when the terminal loses the keyboard, the cursor's row at each move.
So the page's look is applied where every row is made (`followRows` in `terminal_links.js`), not only in `_renderRows`: a
click outside the terminal covered the glass with the assistant's own flat color. Lines and blocks (U+2500 to U+259F) are
shapes on whole pixels there (`drawInk`), because the font's left gaps and colored rims. With WebGL the letters are drawn
anew after the computer slept. Verify with `verify_assistant_startup.py` and `verify_terminal_scroll.py`, and look at a real
OpenCode logo after a click elsewhere.

**Logos.** Developer access is a padlock made of a chip with the app's bolt for a keyhole
(`src/assets/icons/developer-access-chip.svg`, drawn by `DeveloperArtwork` in `owner_ticket_style.py`, also in `heading()`).
The phone app's icon: `mcu-flasher-apk`.

## Shared Sketch: cloud sketches that open by an ID

`main/core/shared_sketches.py` (`CloudSketchService.shared`) shares one revision of a cloud sketch at
`/shared_sketches/<ID>`, outside the account: `mc-flshr-sktch-` and 8 characters for a sketch, `mc-flshr-simul-` for a
Simulator project. Limit 0 is permanent. `direct/cloud/database.rules.json` counts the uses, hides the list of IDs and
refuses a use past the limit; never move such a check into the client, and never publish rules without the owner's yes.
A use is one PATCH of `used` and `claims/<uid>`; `files` opens for two minutes after it, so an interrupted download
retries without a second use. The snapshot has the Cloud's files only: no Secret Keys, no `AGENTS.md`.
Deleting the cloud sketch or the account stops its IDs.

`main/qt/shared_sketch.py` has both windows: `ShareDialog` (Cloud's Actions menu, and **Share** beside Push, Pull and
Versions) and `SharedSketchDialog` (**Shared Sketch** beside Ghost Sketch). The second looks an ID up before it takes a
use and saves the copy in `SHARED/`, beside `Cloud/`: a new folder each time, numbered when the name is taken, its main
file named after the folder, without a cloud link. The project window then opens it through the Existing tab. That
folder is the user's own: no cleanup, update or release build touches it. `_shared_kinds` lets MCU Simulator open both
kinds; Main and Lite send a project's ID there. Lite has it as a tab of Open sketch (`LITE-MODE/python/cloud.py`
`_shared_look`, `_shared_open`, `_shares_of`, `_share`, `_unshare`), Android as `SharedSketches.kt`.
Verify with `verify_shared_sketches.py` (also under the Firebase emulators, against the real rules),
`verify_cloud_rules.js`, `verify_shared_sketch_ui.py`, Lite's `tools/verify.py`, the Simulator's
`selftest/test_cloud.py` and Android's `SharedSketchesTest`.

## December 22: Cloud button, drawing in one frame, Enter, key priority, Lite's editor and terminal

**Cloud button.** `show_cloud_dialog` opens `CloudSketchPanel(this_sketch=True)`: the open sketch only, with Push
changes, Pull latest and Versions once it is linked and **Upload local** until then (`service.sketch(id)` reads that
one entry). The project selector keeps the list. After an upload `_offer_cloud_copy` asks to download the cloud copy
and work on it; `_open_sketch` opens it in the same window when it replaces the sketch just uploaded. A pull maps root
files that `sketch_layout.organize` moved into `src/`, `syncTabPaths` pairs tabs by path ID, and a page that did not
take the restored files is loaded afresh (`EditorPanel.reload_from_disk`), so the window always unlocks. Verify with
`verify_cloud_sketch_service.py`, `verify_cloud_sketch_ui.py`, `verify_cloud_editor_manifest.py`, `verify_sketch_layout.py`.

**One frame, one size.** The editor page fits its sheet in its own resize event (`fitSheet` in `index.html`); Qt's
number only says how the two differ. A glass backdrop stretches its last images during a drag and draws exactly once
the changes stop (`glass._draw_pane_image`, `_KEPT_BORDER`). `make_native` gives only the widgets that host a foreign
window a system window: Qt otherwise makes every ancestor and sibling native, and Windows moves each at its own
moment. `MCUMainWindow.resizeEvent` sends the bars' layout requests at once, `set_spacing` skips a spacing that is
already set, and the cursor filter returns first for paint and move events. While a splitter or window edge is dragged,
`EditorPanel._fit_web_view` lets the page grow to the screen's size inside its clip and fits it once at the end: a page
that follows each step arrives a few frames late and Windows shows the gap as a band. Verify with `verify_glass.py`,
`verify_monitor_matrix.py`, `verify_performance.py` and `node direct/verify_editor_layout_scheduling.js`.

**Web pages below 100%.** At an Interface size under 100% (Mint's Compact is 87.5%) Qt paints only that share of a web
view. Every `QWebEngineView` other than the editor calls `responsive.show_whole_page(view)` before its page loads: the
surface grows past the view and the page's own scrollbar gutters cover the hidden part. The editor corrects itself in
`_fit_web_view`. Verify with `verify_compact_pages.py`.

**Enter in the assistant.** OpenCode 1.x installs its 64 MB plugin package into every settings folder it finds and
answers no Enter until that ends. The app no longer makes such folders (sketch skills go to `.agents/skills`;
`file_utils.retire_opencode_folder` removes a `.opencode` that holds only generated files), and
`opencode_npm.prepare_plugin_packages` installs the package once, from `opencode_plugin_lock.json`, before the
assistant starts. `terminal_links.js` also takes Enter and Escape that an input method hands over (keyCode 229 or
`beforeinput`). Verify with `verify_opencode_repair.py`, `verify_ai_agents.py` and `verify_terminal_scroll.py`.

**Secret Keys.** `CloudKeyPicker` has a check box per key. `secret_keys.priority(sketch)` ("local" or "global", in the
sketch's `secret_keys.json`, which Clean keeps) settles a name both stores hold; `priority_row` sets it in Main and
Lite. The Android app has no such choice yet: the sketch's own key wins there.

**Lite.** `src/editor.rs` and `src/code.rs` are the Code editor, `src/terminal.rs` the terminal; `LITE-MODE/AGENTS.md`
has their rules. `lite_launch.follow_start` watches Lite's start: on a Windows without OpenGL 2.0 it places Qt's software
`opengl32.dll` beside Lite and starts it once more, and Bootstrap removes that file again
once a graphics driver offers it (`drop_software_opengl`). Verify with `verify_lite_launch.py`. The port list refreshes by itself, and recent boards are only in their own menu.

## December 16: the AI presses Clean/Compile/Upload, monitor logs, status button, web colors

**AI buttons.** `src/agent-bin/mcu-flasher` (sh; under Git Bash it uses `src/_python/python.exe`) and
`mcu-flasher.cmd` run `main/core/ai_buttons.py` with `python -I -B -X utf8` (standard library only).
`terminal_frames.terminal_environment(env, sketch=...)` puts `src/agent-bin` first on PATH (keeping the one
key Windows spells `Path`) and sets `MCU_FLASHER_SKETCH` in every app terminal: the POSIX panels, the Windows
Terminal tab and the Windows Assistant helper. The command writes `ai_buttons/request.json` (id, button,
created) in the sketch's build cache; `main/qt/ai_buttons.AIButtons` takes it on a worker twice a second
(older than 30 s: dropped) and answers in `state.json`: `picked`, `refused`, and `pressed` (`state`
running/done, `ok`, `alive` renewed every 10 s, `output` = `MonitorLogs.build_console()` after
`flush_pending_logs("console")`). It presses through `PrimaryToolbar.press(button, done)`: Compile and Upload
use `_save_and_build(upload, done)`, the click's checks and save, and `done(reason)` gives the disabled
button's tooltip, a failed save or the pending AI review count; Clean calls `clean_cache()` without the
dialog. A press ends at the next idle `operation:phase` whose `op` is empty or the button's (a successful
PlatformIO compile reports `op: compile, success: True`). The `mcu-flasher-buttons` skill and AGENTS.md tell
assistants to use it instead of PlatformIO, arduino-cli, esptool or mpremote. Verify with
`verify_build_console.py` (AIButtonChecks run the real launcher), `verify_controls.py` and `verify_ai_agents.py`.

**Monitor logs.** `main/qt/monitor_logs.MonitorLogs` mirrors both monitors as plain text (newest 256 KB) into
`build_console.log` and `serial_monitor.log` in the sketch's build cache within a second; Clear empties a file
and another sketch starts both afresh. The sketch's AI reads them (`sketch_guidance._MONITORS`).

**Status button.** `PrimaryToolbar.action_status` (summary, tone, lines) feeds
`ConsolePanelContainer.show_action_status` and its `ActionStatusButton` (a plain QPushButton,
`btn-action-status`) at the end of the monitor options (`MonitorOptionsFooter.set_trailing`). Compile and
Upload lock only while a Resources job is live (`package:progress` outside `package_jobs.TERMINAL`); Resources
refuses downloads and deletes while a build holds the store (`package_jobs.builds_running`).

**Web colors.** `src/editor/web_languages.js` registers Monaco's html, css and javascript Monarch grammars
(v0.52.2, plus control keywords, function calls and CSS at-rules), colored by `webRules` in index.html.
Verify with `verify_arduino_palette.py`.

**Short-window pixels: Controls, footers, status button.** With captions always above fields, a cramped
window (under 420 px tall) has no spare pixel: `ControlsBar` grid margins are (8, 1, 8, 2) there, and the
bar's sheet (`glass.bar_pane`) is inset from the bar, so one pixel below the fields left them on its rim
(`verify_monitor_matrix.py`: "leaves its sheet"). That pixel came from `_PortStatus`, 13 px tall to match the
10 px caption's 13 px line (14 px set the caption line). `MonitorOptionsFooter` fixes its trailing widget at
its row's height, and the status button's padding rule lists `:enabled`/`:disabled` (the shared `:enabled`
rule outranks a plain `#id` rule).

**Monitor options on short panes.** `MonitorOptionsFooter` is a frameless QScrollArea: its minimum is one
row, its size hint every row (policy Maximum), and the outputs' Ignored height gives way first, so it shows
every row whenever the panel has room and scrolls the rest only on a pane too short for them (200% on
720p/768p). `MCUMainWindow._fit_panes_for_height` adds the extra rows to the tool pane's minimum while the
editor keeps its 150 px; `_size_hidden_tool_pages` calls `fit_width` on hidden pages' footers, as Qt
resizes a hidden page's children only once it shows. A fixed full-height footer once raised the pane's
minimum until the editor got 0 px at 1280x720@200. Verify `verify_monitor_matrix.py` (all 16 monitors).

**Installed: hash ID and External.** `arduino_lib_req._compute_installed_items` gives every item a `source`
(the index release URL, a hand-added library's `library.properties` `url=` or its folder, the core of a
built-in) and `hash_id = package_hash_id(item)` (sha256 of type, name, version and source, 8 hex): cheap, and
one release has one ID everywhere; never hash package contents there (board trees are gigabytes). A Libs
folder the index does not list is `external` only when the index is loaded (`bool(libraries)`), so offline
nothing is called External. `InstalledTab._label` adds ", External" and "  #hash"; search takes `external`
or the hash. Verify with `verify_browser_loading.py` (its `.show_dm_trigger` failure is baseline) and
`verify_package_browser.py`.

**Windows Assistant pane shows with ShowWindowAsync.** `AIPanel._resize_embedded_ai` shows the attached helper
window with `user32.ShowWindowAsync(hwnd, SW_SHOWNA)`, never `SWP_SHOWWINDOW`: only ShowWindow sends
WM_SHOWWINDOW, and without it WinForms keeps the pywebview form (created hidden) invisible, so WebView2 reports
`document.hidden`, xterm skips every render and the page never sends `interface_ready`. The pane then stays on
"Loading…" (black when revealed). 74f5078 made that switch; the VM probe `temp/audit/ai-probe/panel_probe.py`
(launch it with `pythonw.exe`, not `-WindowStyle Hidden`, which hides the first window) found it through
WebView2's DevTools port. Hiding stays `SWP_HIDEWINDOW`, so a hidden pane keeps painting.

## December 15: small screens, port mark, sketch IDs, Secret Keys, src/h, OpenCode repair, Lite

**Controls on small screens** (from the December 14 chain, 15c3241): every caption shows; windows under
800 px high use one 52 px row (mode 5), `_squeezed` falls back to `_is_tiny`, each field row is
`addWidget(field, 1)` plus `addStretch(0)`, and Workspace is a caption-over-row column. The port mark
`toolbar._PortStatus` is 14 px so that row stays 52 px. `PrimaryToolbar` counts the title spinner
(`_DeveloperLogoLabel.spinner_margin`) in each title candidate, and the tiniest one gives the spinner's room
to Project and Resources (`set_spinner_room(False)`). The title starts with the app icon
(`icons.app_icon()`, 20 px, drawn in `paintEvent` inside the label's indent); `icon_room()` is counted
in every candidate too, and the tiniest candidate hides it (`set_icon_shown(False)`). The port mark's inks are
`darker(135)` than the glass inks (the user asked for darker red, yellow and green); Main and Lite share
one color code on every system: green connected, blinking green while any `operation:phase` is busy
(`port_status.set_busy(True)`; it cannot be clicked to disconnect, because the Serial Monitor lets go of the
port during compile and upload), red disconnected, blinking red for a DTR/RTS reset (a reset phase, or the
`port:reset` event that `web_bridge` emits before `_run_reset_waveform` and `UploadLog` emits on esptool's
"Hard resetting via RTS pin"), yellow connecting/reconnecting, blinking yellow for a reachable board with an
issue (`no_server`: the Wi-Fi monitor port refuses; `no_answer`: it times out while mDNS still announces
the board, `_wifi_board_announced`). Blinks are 500 ms; Lite's `port_status` mirrors this. The
port-mark layout check patches `main.core.config.port_owner_window`, since a running MCU Flasher holding
the same port refused the pick. Verify with `verify_responsive.py`, `verify_controls.py`
and `verify_monitor_matrix.py --only 1366x768@100 --only 1024x768@100 --render-dir temp/audit/lowres`.

**Port mark.** `ControlsBar.on_serial_status` keeps `(port, state, generation)` from `serial:status` and
`_refresh_port_status` colors the mark (Wi-Fi glyph for an address, dot for USB); a click while connected
calls `SerialPanel._on_status_clicked`. `SerialPanel.lbl_status` stays hidden, out of the header rows.
`_PortStatus.repaint_area` repaints 2 px past the mark, and `glass.keep_whole_window_updates` turns a Linux
window's partial updates into whole ones below 100% (Mint at 87.5% left old pixels). Never from 100% up: Qt
sends every changed pixel there, and at 112.5% each spinner frame repainted the whole window (half a core).
`ota_network.discover(hosts=...)` also asks the selected and returning boards at their own address (unicast
mDNS from a port other than 5353 is answered directly, RFC 6762 6.7); Lite starts the same monitor loop.

**Hidden sketch ID.** `cloud_sketch_service.new_sketch_tag` makes `$MMDDYY\HHMM!<sketch>#<8 random>`, a new
one per update; it is never shown, logged or written into a sketch folder. `local_copy_state(root, id)`
returns (edited here, changed in Cloud); `CloudLocalConflict` marks a same-named unlinked folder. The Cloud
panel asks before replacing a differing saved copy; Lite opens the saved copy with a notice. The user
publishes the Firebase rules for tags and `secret_vault`.

**Secret Keys.** `main/core/secret_keys.py`: sketch, computer and Cloud Keys stores, AES-GCM under the
computer's key. Cloud Keys live in the account's `secret_vault` (`key`: a random vault key, write-once in
the rules; `keys/NAME`: values sealed with it) with no passphrase: the user rejected one (December 15);
signing in is all any computer needs. Every sign-in, new account and restored session runs
`CloudSketchService._sync_secret_keys` (`refresh_cloud` into `cloud.json`, sealed with the computer key, for
builds); sign-out runs `forget_cloud`. C/C++ get `#define NAME "..."` from the forced include `mcu_secret_keys.h`
(`build_src_flags`), MicroPython a `secret_keys.py` sent with the program, each with only the names its
sources use. Values never reach logs, notices or sketch files. UI: the red glass SECRET KEY button
(`#tab-secrets`, `editor_panel.secret_keys_requested`) and the Local Keys, Global Keys and Cloud Keys
tabs of `secret_keys_window.py`. Signed out, Cloud Keys hides the list, fields and Save/Delete
(`_show_key_editor(False)`) and shows `sign_in_panel`, whose Sign in opens
`show_cloud_dialog(sign_in_only=True)`: that panel never lists sketches and closes on `signed_in`, and
Cloud Keys shows at once; never list cached cloud names without an account. Verify with `verify_secret_keys.py`.

**Secret Keys, December 16: types, table, password.** Each key has a type (`secret_keys.TYPES`: Arduino C++
and `py:` MicroPython types; `types/NAME` beside `keys/NAME`); `literals()` writes the C/C++ macro and the
MicroPython value and refuses values that do not fit. The window is a 3-column table (Type | Variable | Key, a
`_KeyCell` per key: masked text and its own eye) above the entry row (type combo, name, value);
`_fit_columns` sizes the Fixed header sections and the entry fields together on every viewport resize (Qt
emits no `sectionResized` for Stretch columns, so the fields once kept 100 px). A name that exists asks
(`QMessageBox.question`) unless it was picked from the table. Every opening shows the gate first (`showEvent`;
a non-spontaneous `hideEvent` locks it and bumps `_opening`, so answers from before the close are dropped):
the account's `secret_vault/password` (`scrypt:salt:hash`; a new one is 6 to 18 characters, `password_problem`, owner Dec 16, and older longer ones still open; cached in `cloud.json` per account
so it opens offline and signed out) or, online, the account password (`verify_account_password`, which
keeps the session) followed by an offer to change it. Signed out with no cached check, `_open_gate` opens
the keys at once (owner, December 16: Local and Global Keys need no account; only Cloud Keys shows
`sign_in_panel`). `_open_check` is the check that opened the window ("" with no account); `_show_cloud`
re-gates (`_lock` + `_open_gate`) while it is not the signed-in account's, so a sign-in from the panel or
elsewhere asks for that account's password (or a new one) before Cloud Keys shows. The rules gained `types/$name` and `password`: the
user publishes them; until then saving a type or password is denied.

Show the password in a compact native Secret Keys window. After unlock, center
each resize frame and fit it to the work area. On Wayland, remap the transient
once at its expanded size so the compositor places it over the workspace, then
animate the page from the center. Keep the unlocked session through that remap
and honor reduced motion. Verify both native sizes with `direct/verify_secret_keys.py`.

**Web Bundle upload (December 16, owner: "very critical").** Before this, no real upload wrote data/:
the fast esptool write (Windows, `_upload_worker`) returned after the firmware, and Linux's
`_native_upload_worker` (`use_native_upload` is True on Ubuntu/Mint/Fedora) ran `-t upload` only, so
the board said "Web Bundle index.html is missing." Now `main/core/web_bundle_image.prepare` reads the
filesystem partition (data, subtype 0x82/0x83) from the build's partitions.bin, builds the image with
PlatformIO's tool-mklittlefs (-p 256 -b 4096 -s <partition size>) and: the fast path adds
`0x<offset> web_bundle_littlefs.bin` to the same write-flash (`_attach_web_bundle`, own "Web Bundle"
progress stage); the PlatformIO paths write it with one more esptool session (`_write_web_bundle_image`).
ESP8266 keeps `uploadfs`. A scheme without a filesystem partition, a missing tool or data/ too big gives
an error line + warning notification and the firmware still uploads. Arduino CLI boards warn that data/
was not written. Verify with `direct/verify_web_bundle_upload.py` (real mklittlefs, no board).
The owner's first board test failed at Connecting ("No more data to read from the serial port"):
the separate write ran after `_require_board_restart`, which attaches the Serial Monitor to the
native USB port. Now `_send_web_bundle` runs right after the firmware and BEFORE the restart
(`--after no-reset` when the app's restart follows), pauses an open monitor, waits for the port and
tries 3 times (2 s, 4 s) with a plain warning line per retry; ESP8266 `uploadfs` retries the same way.
One write on every OS (owner, December 16: "combine them just like on Windows"): Ubuntu's
`use_native_upload` now sends ESP32/ESP8266 Arduino serial boards with a PlatformIO manifest to
`_upload_worker`, as Windows does (AVR and native programmers stay on `_native_upload_worker`), so Linux,
Mint and Lite write firmware + LittleFS in one esptool session. ESP8266 with data/ skips the fast write
(its FS address is in the linker script): PlatformIO's upload, then `uploadfs`. The separate
`_write_web_bundle_image` session is left only for PlatformIO fallbacks (no fast binaries, non-Arduino).
Console format (owner: "use different colorway for LittleFS"): the LittleFS write prints its own
`WEB BUNDLE (LittleFS)` section, a "Web Bundle" box (files, partition, offset), one keyed
`Flashing LittleFS [▰…] | % | KB/KB | verified` row (`_append_upload_progress(..., key="littlefs-flash")`)
and a "LittleFS Upload" result box, all in the `littlefs` / `littlefs_header` tags (ORANGE in
`main/core/log_colors.py`; boxes via `_print_info_box(..., tag=)`). esptool's raw lines stay hidden;
a failed try shows its error lines, the last try shows the tool's output (`_littlefs_failure`).

**HTML View answers (December 16).** `sketch_tools/viewer.ViewerPane._live_loading`: QtWebEngine
reports an HTTP error answer (a board's 404 "Web Bundle index.html is missing.") as a failed load with
`ErrorDomain.HttpStatusCodeDomain` and still renders the body, so View shows the device page with
"The device answered: HTTP 404 Not Found…" (`device_answer`); only other failures say "Connection
failed: <reason>" (`failure_reason`). Verify with `direct/verify_viewer_answers.py` (loopback only)
and `verify_sketch_tools.py`. The tab bar keeps 12 px before Secret Keys and fades a scrolled edge
(`.more-start`/`.more-end`, `markTabBarEdges`); `verify_editor_review_ui.py` checks it.

**Editor tabs (December 15).** `src/editor/index.html` tabs are `draggable=false`: HTML5 drag on the
tabs started QtWebEngine's native drag loop, which swallowed the next clicks (the "next tab can't be
clicked for a moment" report). A tab opens on `pointerdown` (`tab.click()`); the trusted click that
follows is suppressed. Reordering is pointer-based past 6 px, source tabs only. `arrangeProjectTabs`
keeps Web Bundle tabs (`data/` + .html/.htm/.css/.js/.json/.txt, `isWebBundleTab`) after a
`.tab-divider`, sorted by path, and never movable; `saveTabOrder` writes sources then web files.
`has_web_bundle()` (data/index.html) makes the + chip open New file without the Web Bundle menu.
The editor's full reload (startup, AI review reload, Cloud reload) gets its tabs from
`EditorPanel._start_editor_storage` -> `get_cloud_project_files()`, so that strict list carries
`WEB_EXTENSIONS` too; without them the AI's data/ files vanished from the tabs (Dec 16 owner report).
An AI button press is told as a notification ("The AI pressed X", `ai_buttons._tell`), never a
console line.
`arrangeProjectTabs` also moves `#tab-add` into `#tab-bar` right after the source tabs, ahead of the
divider (owner's ask); the bar's MutationObserver calls it first, because the bundled loader clears
`#tab-bar` with innerHTML and would otherwise drop the chip. `moveDraggedTab` inserts past-the-end
drags before the chip.
Verify with `verify_project_file_lifecycle.py`.

**Layout and web files.** `sketch_layout.organize` moves root `.h`/`.hpp`/`.cpp`/`.c`/`.S` into
`src/h`/`src/hpp`/`src/cpp`/`src/c`/`src/S` (`file_utils.ORGANIZED_FOLDERS`; suffixes compare lower-case, so
`.S` is `.s`) and rewrites quoted includes, leaving a root `.c` that defines main and root `.md` notes in
place; `web_bundle` creates `data/` only from the + menu, with the animated welcome page in `_WEB_FILES`: three files that
load nothing else, hold no `$` or backslash (the APK's `SketchLayout.kt` has the same text) and call only `/api/led`.
After an ESP8266 upload
`_upload_web_bundle` runs `-t uploadfs`; MicroPython stages `data/` to `/data`.
`file_utils.get_project_root_source_files` lists `SOURCE_FOLDERS` and `data/`. Verify with
`verify_sketch_layout.py`.

**Arduino C mains.** `sketch_project.defines_c_main` finds a top-level `int main(void|)` `{` with comments and
strings stripped; `main_sketch_files` lists every root claim (the `.ino` with setup and loop, each root `.c`
main). `inspect_sketch_root` opens `<folder>.c` as the main, offers the folder rename for one misnamed `.c`
main and opens two claims with `duplicate_main` and a warning. `web_bridge.duplicate_main_files` feeds the
editor's bold red `main-conflict` tabs (`markMainConflicts`), `_block_if_duplicate_main` refuses Compile and
Upload, and either main stays deletable. Lite's `_refuse_duplicate_main` refuses to open such a sketch.
`project_scaffold` writes `INO_MAIN_TEMPLATE` or `C_MAIN_TEMPLATE`/`C_BLINK_TEMPLATE` from the New tab's
Main sketch choice (no default; `.c` never gets a `.cpp`). Cloud sketches carry root `.md` notes as
`note~NAME.md.txt`. PLC is a Standard Arduino sketch (`project_language` stays `arduino`) whose main is a
root `<folder>.S`: `defines_asm_main` needs `.global`/`.globl main` and a `main:` label outside comments,
`MAIN_EXTENSIONS` keeps the uppercase `.S`, `S_MAIN_TEMPLATE`/`S_BLINK_TEMPLATE` come from the dialog's
`PLC (.S)` language (UI-only `project_dialog.PLC`) and the Ghost prompt's PLC button (`GhostSketch.S`).
`_block_if_main_needs_avr` refuses a `.c` or `.S` main on a non-AVR board; tags and cloud rows read PLC.
Verify with `verify_c_main.py`. `src/modules/library_dependencies.py` reads `depends=`/`dependencies`;
`_generate_platformio_ini` pins what a collection holds and `_prepare_library_dependencies` downloads a
missing one before Compile and Upload (`verify_library_dependencies.py`).

**Sketch types, tabs and file windows (December 19).** New Sketch's **Sketch type** combo and the Ghost
prompt offer the same four types, `project_dialog.SKETCH_TYPES`: Arduino C (`ARDUINO_C`, a `.c` main),
Arduino C++ (`.ino`), PLC (`.S`) and MicroPython (`main.py`); `SKETCH_MAINS` maps each to its language and
main. The combo has no default; the Ghost prompt has four buttons and no Cancel (`_ProjectPrompt.closable`:
X and Esc close it). `ghost_sketch` starts Arduino C from `GhostSketch.c` (`C_MAIN_TEMPLATE`). Editor tabs
come from `web_bridge.is_sketch_tab_file`: `TAB_EXTENSIONS` (.ino .h .cpp .c .S .html .css .hpp .js .txt and
user `.md`; MicroPython adds `.py`), never `AGENTS.md` or an app-generated instruction file
(`_is_mcu_generated_instruction_file`), and no `.json`. A `.md` tab gets **Preview**/**Edit**
(`src/editor/markdown_preview.js`): an escape-first renderer (headings, lists, tasks, tables, code, quotes),
https images only, links opened by `EditorBridgeAPI.open_external_link` (http, https, mailto). Monaco colors
`.S`/`.s`/`.asm` with the `asm` grammar (AVR instructions, branches, registers, directives, labels), `.json`
and `.ini`/`.cfg` in `web_languages.js`; plain upper-case identifiers color as constants in C and C++ (AVR
registers such as `PORTB`). `NewFileDialog` is a grid of checkable file-type tiles (`extension_buttons`,
`selected_extension()`) with the destination shown under the name. Verify with `verify_projects.py`,
`verify_c_main.py`, `verify_editor_features.py`, `verify_cloud_editor_manifest.py` and
`verify_project_file_lifecycle.py`.

**AI-installed libraries (December 19).** `mcu-flasher library "NAME[@VERSION]"` writes a `library` request
(`main/core/ai_buttons.py`); `AIButtons._library` refuses while an action runs, then runs
`main/core/library_install.install_library` on its own worker: `find_library` takes an exact name, a header
or one close name (else it lists suggestions), and the Library Manager engine (`arduino_lib_req`) downloads,
verifies and unpacks the release into `_get_download_dir()/Libs`, refusing while a build holds the store. The
answer is `pressed` with `note` and no Build Console output; notifications tell the user. The skills
(`mcu-flasher-buttons`, `mcu-sketch-target`) allow it only when the user asks. Verify with
`verify_build_console.py` (LibraryInstallChecks, AIButtonChecks). Since December 21 a header that several
libraries ship picks the one whose name spells it (`Adafruit_NeoPixel.h` -> Adafruit NeoPixel).

**December 21 batch.**
- AI Flavour: `mcu-flasher flavour [MENU=OPTION ...|default]` writes a `flavour` request; `AIButtons._flavour`
  (main/qt/ai_buttons.py) validates every pair first with `flavour_pick` (ID or name, any case, `default`), then
  calls the backend's `set_flavour`/`restore_flavour` as the Flavour menu does; Upload Speed and a restore go
  through the window's hooks (`upload_speed`, `flavour_restored`) so Controls follow. The answer's note is
  `flavour_text(state)`; a change raises a notification. Refused while compiling/uploading and for MicroPython.
  Lite has no AI buttons; it reads the same flavour.json. Verify `verify_build_console.py` (AIButtonChecks).
- AI review colors (src/editor/index.html): light tints (.16) of `--diff-add/modify/remove-*`; modified lines
  blue, no red underline (the original text is the line number's hover and a hover-only decoration). A pure removal is a
  red Monaco view zone with the original lines (`removedZonesByModel`, `renderRemovedZones`, marginDomNode
  markers), anchored by index to its `ai-edit-removed-anchor-line` decoration, redrawn on model change and
  content change, cleared with the decorations. Verify `verify_ai_diff_colors.py`, `verify_editor_review_ui.py`.
- Clear Serial Monitor on Action also clears when an upload's write begins (`MCUWebBackendAPI.emit` sees
  `operation:phase` flash/upload -> `_clear_serial_for_upload`), and once more as the open monitor closes
  (`_serial_clear_on_close`): old firmware output from the compile no longer survives. Lite inherits it.
- MicroPython firmware: `_prepare_boards` fetches ready-made firmware (release archives, ESP8266 image) 4 at a
  time (`_fetch_released_boards`), then builds what is left with `prebuilt=False`. Verify `verify_micropython.py`.
- Cloud: root notes that are the app's instruction files (`AGENTS.md`, or signed by the generator) never upload,
  are dropped from an older cloud snapshot, and a pull never overwrites or deletes them
  (`_app_instruction_note`). Verify `verify_cloud_sketch_service.py`.
- Updates and Git: `app_update.git_ready`/`git_check_timeout`; Windows Bootstrap gets MinGit when the API check
  is unavailable and checks again, and has a "Checking Git for Windows" step; Linux launch checks through Git.
  Verify `verify_app_update.py` (BootstrapGitChecks).
- AGENTS.md is the AI's alone: `file_utils.is_app_instruction_note` (APP_INSTRUCTION_NOTES or a generated
  note) keeps it out of tabs, Find all (`project_search`), the Project selector's file list, Secret Keys'
  sources, the delete-file count and AI review (`AIEditWatcher`). Verify `verify_project_search.py`.
- Hard Reset's boot bar: the waiting row is tag `orange` (warning rows never replace in either console), so
  the Connected row takes its place. Verify `verify_build_console.py` and Lite's
  `hard_reset_leaves_only_the_connected_boot_row`.
- Busy locks: Main's toolbar disables Resources in `on_operation_phase` (Project and Cloud already were);
  Lite's `action_running()` locks Open sketch, Recent sketches, the picker window and Cloud Keys' Sign in.
- Clear Serial Monitor on Action starts checked (config default and every fallback; Lite preferences).

**Lite Secret Keys password.** Lite's worker adds `secret_keys._home()` to `protect_original`'s writable
folders, so **Keep my password** can create `computer.key`. `keys._serve` answers any failure with the
window's Try again gate, never a hung spinner or a traceback in the Build monitor (`LITE-MODE/tools/verify.py`).

**OpenCode and the Windows runtime.** `opencode_setup.ensure_opencode_cli` installs `opencode-ai@latest`
with npm under `tools/opencode-npm` (certificate `npm_prefix`), with the pinned archive as fallback.
OpenCode 1.x refuses a database without a `session` table (2.x writes `session_v2`), so
`src/modules/opencode_repair.py` moves it to `opencode.db.unusable-<stamp>` from Bootstrap, setup and both
AI panels; a working OpenCode is never reinstalled. `private_python_guard.restore_missing_runtime_files`
copies back files a debloated Windows removed (`html.entities`). Verify with `verify_opencode_repair.py`,
`verify_ubuntu_opencode_setup.py`, `verify_ubuntu_ai_panel.py` and `verify_private_runtimes.py`.
The agent list's right-click Repair OpenCode… (`AgentPicker.repair`) runs `src/modules/opencode_reinstall.py`,
the owner's full reinstall: back up config and auth.json to `~/opencode-backup-<date>`, stop, uninstall
every channel, wipe its XDG folders, then `winget install -e --id SST.opencode` or `curl -fsSL
https://opencode.ai/install | bash`. sudo steps become notes, never commands. `opencode_npm.find_cli` checks
`%LOCALAPPDATA%\Microsoft\WinGet\Links\opencode.exe`, since the app's PATH predates winget's. Verify with
`verify_opencode_reinstall.py`.

**Serial access.** b2ce2ef's in-app offer (`serial_access_needed`), and from Mint
`platform_runtime.regain_serial_group()` with `keep_files_private_to_group()` in `mcu_flash_gui.py`: a
listed member whose session predates the group re-runs under `sg` (`MCU_FLASHER_SERIAL_GROUP` stops a
loop, umask gains 022). `LITE-MODE/run.sh` does the same in bash. Verify with
`verify_linux_distributions.py`.

**Lite.** One click on the logo opens About (`LogoGesture::take_clicks`, `take_logo_clicks`; five clicks
still wait for `ready`), the header has no "by Naph", and `port_mark` sits beside Serial port while the
monitor's port box shows only the port. After a Rust change rebuild `UBUNTU`, `UBUNTU_ARM64` (cargo-zigbuild,
glibc 2.39) and `WINDOWS.exe` (zigbuild with `WINDRES=~/.local/share/zig-0.14.1/windres` and `AR=~/.local/share/zig-0.14.1/zig-ar`, wrappers that run `zig rc` and `zig ar`; zig 0.14.1 is `~/.local/bin/zig`), then run
`cargo test`, `tools/verify_layout.py` (46 previews) and `direct/verify_lite_launch.py`.
Lite's worker snapshots and stages the `src/` folders and `data/` (`_layout_folders`, `_first_root_file`)
and copies a sketch's sealed Local Keys (`_stage_sealed_keys`). In Lite `APP_ROOT` is the engine snapshot,
so `isolation.child_setup` points `secret_keys._home` at the main app's `src/.user-data/<os>/data/secret-keys`
(computer key and Global/Cloud Keys). `tools/verify.py` covers both; another sketch opens with no board there too.

**MicroPython firmware step.** When Upload finds no MicroPython, `micropython_backend.flash` heads its step
`FLASHING MICROPYTHON FIRMWARE (esptool)` (stage "Firmware flash"), `_flash_recipe` writes images in address
order (bootloader, partitions, firmware, matching [1/3]..[3/3]), and the sketch continues under
`RESUMING UPLOAD`. Verify with `verify_micropython.py` and `verify_upload_logging.py`.

## December 10: Lite's Cloud tab and Logs on every port

Lite's Open sketch dialog has **Recently opened** and **Cloud** tabs, on Browse/Open sketch's row
when it fits. `LITE-MODE/python/cloud.py` runs the main app's `CloudSketchService` on one thread
(one request at a time, one `cloud` event each): sign in (remember me), list with language tags,
open, Save to Cloud (Replace / Save a copy on a name conflict). Its source root must be the main
app's download folder (Lite's engine snapshot names a private one), and only that thread writes
there, inside `isolation.writable_here`. Open downloads a missing copy, pulls the newest revision
only into a copy whose sources match its link and no other window has open, then `cloud:open`
goes through the ordinary `project` path. The window numbers every request in `id` (`send()`), so
request fields never use `id` (the sketch goes as `sketch`). The `project` event's `cloud` flag
turns Save to Cloud off for a Cloud copy. Lite's Logs list sits beside the baud on USB and in its
place on Wi-Fi.

## December 6: terminal zoom, Codex without its daemon, Auto-Save, Cloud passwords, sketch skills

**Terminal zoom.** `terminal_links.js` maps Ctrl+= / Ctrl++ and Ctrl+- to `host.zoom(±1)`, and Ctrl+0 to
`host.zoom(0)`; none of them reaches the shell. On POSIX, `PtySession.zoom` emits `zoomed` and
`PosixTerminalPanel._zoom` resizes every session. Ctrl+0 returns to `get_monitor_font_size()`. On Windows, the
project-terminal page zooms all its shells itself (`setFontSize`); Ctrl+0 returns to the last `font` message.
Zoom is kept in memory only. Verify with `verify_terminal_scroll.py` and `verify_posix_terminal_state.py`.

**Codex always runs as `codex --yolo`** (owner, 2026-12-25: "Always run codex with 'codex --yolo' no arguments"), from `ai_agents.py`'s `arguments`. `--no-daemon` follows it only in the cases below.

**Codex `--no-daemon`.**
- A sketch on network storage (`is_network_storage`: UNC paths, mapped drives, Linux SMB/NFS/GVfs/SSHFS) starts Codex with `--no-daemon`.
- An unexpected Codex exit relaunches once with it when either Codex never showed its interface, or its output
  names a background-server failure (`codex_daemon_start_failed`, which knows Codex 0.174's own phrases).
  This is `OpenCodeSession._ended` on POSIX, and `codex_launch_failed` → `codex-daemon-failed` on Windows.
- "failed to open daemon process: Access is denied. (os error 5)" on Windows (owner, December 28) is a note in
  `~/.codex/app-server-daemon/daemon.pid` whose process number belongs to a system service since the last restart
  (openai/codex #54569, #66822). `main/core/codex_start.py::background_server_usable` puts such a note aside before each
  start, and only then: a note about a real Codex server that may not be opened means `--no-daemon`. Codex also refuses to
  start its server in a Windows job without breakaway, so its `Agent.background` is set and project terminals allow it too.
- A typed `codex` in Main's and Lite's terminals passes `src/agent-bin/codex-start`, which is on PATH only where Codex is
  installed. It runs exactly what was typed, and a session that ends at once because of the server starts again with
  `--no-daemon`. It never adds `--yolo`: the person chose the words.
- Both headers show the `--no-daemon` capsule (`assistant_loader.no_daemon_badge`) from 440 px.
- Verify with `verify_assistant_startup.py`.

**Auto-Save hides Save and Save All** on a sketch on disk (`PrimaryToolbar._saves_hidden`). They leave the width
budget, the responsive signature and the compact Actions popup. A Ghost Sketch keeps Save. Verify with
`verify_controls.py`.

**Cloud passwords.**
- "Forgot password?" sits under the sign-in fields. `CloudSketchService.send_password_reset` sends
  `sendOobCode` PASSWORD_RESET and never tells whether the address has an account.
- Account › "Change password…" (`_CloudPasswordDialog`) runs `change_password`. It checks the current password
  with `signInWithPassword`, runs `accounts:update`, keeps the new tokens and updates a saved login for that
  address. Passwords are redacted from errors.
- Verify with `verify_cloud_sketch_service.py` and `verify_cloud_sketch_ui.py`.

**Sketch skills** (`main/core/sketch_guidance.py`) are now five: `sketch-workflow`, `mcu-sketch-target`,
`serial-monitor-output`, `html-preview` and `sketch-schematic`. `html-preview` teaches self-contained pages in
root string literals that the sandboxed Preview renders, with data through `fetch`. `sketch-schematic` teaches
the `<start-%TYPE%MODE%…%-end>` pin comments the Schematic reads. Their examples are checked against
`extract_pages` and `analyze_project_gpio` (`verify_ai_agents.py`). Refresh the tracked `.agents/skills` copies
from `sketch_skills(micropython=None)` after any change.

**Bootstrap and the terminal engine.** `offline_bootstrap.ASSETS`, `_startup_required_paths` and
`ASSISTANT_ASSETS` list `xterm-addon-webgl.js`, `xterm-addon-unicode11.js` and `terminal_links.js`. Without them a
damaged copy would silently lose WebGL rendering, Unicode 11 widths, keys and links.

## November 26: unplugging, boards, assistants, reverts and quiet Windows setup

**Serial ports.** `main/core/port_inventory.py` compares cheap hotplug evidence and the
full scan runs only when it changes, off the GUI thread. One connection is closed
once, through `monitor_connection.retire_connection`, after its own reader has left
the driver (`track_reader`): the operating system reuses handle numbers at once, so
closing under a reader, or twice, can shut an unrelated handle and take the app down.
A board returning under another name is reselected only when `usb_identity` matches
exactly one new port. Never touch Qt widgets or a serial object from a port worker.
`SerialTextDecoder(collapse=...)` summarizes runs of unreadable bytes; readable text,
isolated control bytes and the complete copy history stay. An ESP8266's boot ROM prints at 74880 baud at every
reset: with `startup=startup_noise(platform, baud)` the decoder holds a burst of that size until text, silence or its
limits tell, and shows one line for it. Only a reset the app made (`expect_startup`, called by the monitor's `hold`) or
text right after the burst counts, so a wrong baud rate is still reported. The APK's `StartupNoise.kt` follows the same
rules. Verify
`verify_port_replug.py`, `verify_ubuntu_ports.py` and `verify_serial_reader.py`.

**Boards.** `main/core/board_labels.py` shows one row per build target (platform and
board ID). MCU Flasher's download names the row, then Arduino IDE's, then PlatformIO's;
Arduino CLI targets stay separate and same-name boards keep their ID. Nothing on disk
is deleted. Saved names resolve through `canonical()`/`resolve_label`, which returns
nothing rather than guess. Both products use it. Verify `verify_board_labels.py`.

**AI Assistant.** Opening it shows `agent_chooser.py`'s list: Antigravity, Codex, Claude,
Hermes and OpenCode (Built-in). `main/core/ai_agents.py` finds agents by files only and
never runs one to check; `src/modules/agent_setup.py` downloads one only when chosen,
for this account, from its maker, as complete files, and ends the whole tree on Cancel.
`start_agent(id)` starts it, the button beside Restart returns to the list, hide/reveal
keeps the session and reopening lists the last choice first. Bootstrap still prepares
only OpenCode and the never-update rule is unchanged. Antigravity always starts as
`agy --dangerously-skip-permissions` (`Agent.arguments`, both launch paths), and only a
native `agy` counts (`Agent.native`): the Antigravity editor's script of that name opens
a window. That is the app's launch; assistant delegation keeps `agy-delegation`'s limits. Tests patch
`last_agent`/`remember_agent`. Verify `verify_ai_agents.py`, `verify_ubuntu_ai_panel.py`
and `verify_assistant_startup.py`.

**Hermes stays inside the app.** Its installer brings its own Python, Node.js, npm, pnpm, uv,
ripgrep and ffmpeg plus caches, about 3 GB. `Agent.isolated` makes `ai_agents.isolation()` keep it
in git-ignored `.ai-agents/<host_namespace>/hermes` on Linux: `data` is `HERMES_HOME`
(program, tools, caches, settings, sign-ins), `home` stands in for HOME and the XDG folders
while the installer runs (`installer_environment`), so its `~/.local/bin` launchers, shell
profile lines and uv's own caches land there, and `tmp` holds temporary files. Only that copy
counts (`candidates`); a `~/.hermes` elsewhere is never started. Sessions get `HERMES_HOME`,
`HERMES_GATEWAY_LOCK_DIR` and the temporary folder, and lose the app's `PYTHONPYCACHEPREFIX`
(`None` in `agent_environment` removes a variable). After its installer, `agent_setup` runs
`hermes config set cli.expose_on_path false`, because `hermes update` would otherwise publish
launchers in the real `~/.local/bin`. HOME stays the user's own in sessions, so borrowed logins
(`~/.claude`, `~/.codex`) and the commands Hermes runs keep working. Windows keeps
`%LOCALAPPDATA%\hermes`: Hermes's deepest files (about 290 characters below its home) already
need long-path support there. Updates, releases, source copies and both cleaners leave
`.ai-agents` alone.

**Reverting AI edits.** `main/core/ai_revert.py` reads the saved sessions and plans;
`AIReviewManager.plan_ai_revert`/`apply_ai_revert` write through the ordinary journal.
AI Changes offers Revert edit, Revert prompt and Revert session, also for earlier sessions, with a
preview (`ai_revert_dialog.py`) that names what cannot be undone because it changed
since. The history stays in the sketch, hidden on every host (`hide_ai_history`), and
fixtures never touch a real one. Verify `verify_ai_revert.py`.

**Windows setup.** WebView2 comes from its bundled installer (`installers/`) and Arduino CLI
from the checked per-account archive, with its bundled MSI second, so neither asks for permission.
Neither uses winget: winget's source fails on some PCs (0x8a15000f). Only Node.js LTS still tries
winget first.
`src/modules/https_trust.py` (`ensure_https_trust`, called by Bootstrap, the workspace
and `micropython_tools`) adds certifi's list to Python's default HTTPS context and sets
`SSL_CERT_FILE` for child processes on Windows: PCs with few root certificates fail
GitHub otherwise, which broke ESP-IDF/MinGit downloads. Setting `SSL_CERT_FILE` inside
a running process does not help; it must be set before a child starts.
Before Qt exists (fresh copy or recreated `env`), `bootstrap_console.ConsoleBootstrapView`
opens `bootstrap_holding_window.HoldingWindow`, a ctypes-only window with the step and
elapsed time, so pythonw never shows nothing for minutes; failure never stops setup.
It says that the setup window is built with Qt and that Qt downloads first, and it
draws the PySide6 pip row's percent as the app's own 24-cell bar (`holding_text`),
fed by `ConsoleBootstrapView._on_update_block`; it covers only that download.
Bootstrap claims the AppUserModelID before its QApplication, and `main/qt/taskbar.py`
`relaunch_icon()` copies the icon to `%LOCALAPPDATA%\MCU-Flasher` when the app runs
from a network share, since the taskbar cannot use an icon on a share. From a share
QtWebEngine's sandboxed renderer cannot start (ProcessGone 18, SBOX_ERROR_CREATE_PROCESS),
so `runtime_resources.use_local_webengine_runtime()` (from `configure_webengine_environment`
and Bootstrap's worker) copies PySide6's DLLs, `QtWebEngineProcess.exe`, `resources` and
`qtwebengine_locales` once per PySide6 build to `%LOCALAPPDATA%\MCU-Flasher\webengine\<key>`
and sets `QTWEBENGINEPROCESS_PATH`/`_RESOURCES_PATH`/`_LOCALES_PATH`. Never add
`--no-sandbox`; only the process path local crashes 0xC0000409. `PromptLedger` asks once
per component and installer; setup or repair asks again on purpose. Every start
runs the full checks, and a normal one repeats no settled question.
Install CH34x from WCH's complete driver set in `installers/CH34x/` with
`pnputil /add-driver CH341SER.INF /install`, as CP210x is. There is no vendor
setup window: a refused INF leaves setup incomplete and the log shows PnPUtil's
output. If CP210x is missing, use the universal `silabser.inf`
with `pnputil /add-driver … /install` and import `UpdateParameters.reg` once
Windows confirms staging. Check the exact published packages through SetupAPI.
Node.js uses the WinGet source explicitly and falls back to the verified
per-user archive, then the MSI. Keep WinGet output in Technical details and
replace download status when the installer or OpenCode starts.
Verify `verify_windows_components.py`, `verify_package_jobs.py` and `verify_bootstrap_updates.py`.

Embeddable Python goes straight to `windows_virtualenv.py` with its verified
virtualenv and pip seed. Keep routine PlatformIO percentages in live rows and
record named package installs and actual failures in the log. Windows MicroPython
uses the same environment creator. `virtualenv_arguments` always passes `--copies`
on Windows: symlinks on an SMB share become 0-byte DLLs and python.exe exits
0xC0000715. ESP-IDF's env is removed and rebuilt when its python.exe can't run.
`tool_store()` moves to `%LOCALAPPDATA%\MCU-Flasher\micropython` when `src` is on a
network share (`_local_windows_store`): junctions can't target a share, so GCC's
short path needs a local store. The PlatformIO core keeps the mapped drive letter: `Path.resolve()` turns
`N:` into `\\server\share`, SCons rewrites that to `/server/...` and GCC loses
`Arduino.h`, so `_short_platformio_core_alias` passes the store through
`main.platforms.windows._mapped_drive_form` before aliasing or falling back. `_build_firmware` first tries the board's release
archive (`_FIRMWARE_ASSETS`: size and SHA-256 per board id, tag `_FIRMWARE_TAG`):
it must hold exactly `_PREBUILT_FILES` for the board's chip and replaces the build
folder; anything else falls back to a local build. New archives come from a store's
`builds/<id>/firmware`, zipped with those member names. `_idf_export` sets
`ESP_IDF_VERSION` (major.minor): esp_wifi_remote sources `idf_v$ESP_IDF_VERSION`
Kconfig files, and without them the P4 build fails at "Unknown Slave Target". Firmware builds size compiler jobs with `_firmware_jobs` (store and source only,
`storage_only=True`): the app folder on a network share otherwise caps them at one. Run ESP-IDF scripts with isolated sibling
imports and UTF-8, and keep CMake and GCC on the short verified toolchain paths
through Bootstrap and upload-time firmware builds. Use one temporary CMake
project per Windows board and up to two build workers sharing the compiler
budget. Use files for qstr inputs and GCC response files for preprocessing.
Verify first-install Cloud reset with a pre-created Python environment and with
a direct workspace launch in `verify_cloud_sketch_service.py`. Verify the
MicroPython path, qstr arguments and build queue in `verify_micropython.py`.

**Lite.** `LITE-MODE/AGENTS.md` owns its rules: the window reopens as it was left
(`src/preferences.rs`), the worker's first state gates every request, Resources puts
sample code beside its list, Open sketch is as large, the monitor baud sits in the
Serial monitor and the upload speed in Connection.

**Cards and windows.** Notifications and Compatible Devices are `card_browser.py`
documents: one selectable text, painted glass sheets, details on the arrow or Enter,
the newest notification first. Helpers call `app_identity.claim_process` before their
first window and `claim_application` after, so one icon stands for the app. The
Windows terminal uses the shared header (New PowerShell, New CMD, Clear, End session).

**No live syntax checker.** Code is checked only by compiling; the Build Console shows
each compiler error with its file and line. The old checker, its Syntax Check tab,
Monaco markers and `realtime_check_*` bridge calls are gone: do not bring them back.
Typing only sends the dirty state and recovery text (`update_editor_buffer`). Clean and
the metadata hiders still remove or hide an old `.mcu_flash_syntax_errors.json`.
Verify `node direct/verify_editor_resources.js` and `verify_editor_review_ui.py`.

**Skills for every assistant.** `file_utils._install_sketch_skills` writes the sketch's
skills (`sketch-workflow`, `mcu-sketch-target`, `serial-monitor-output`, from
`_sketch_skills()`) for each agent found by files (`_installed_agent_ids`, cached 15 s):
`.agents/skills` always (OpenCode, Codex and Antigravity read it), `.claude/skills` for
Claude (OpenCode reads it too), and the isolated Hermes's own
`skills/mcu-flasher`, because Hermes loads project skills only from trusted git checkouts.
Skills of agents no longer found are retired only when they are ours (marker, or our name
with `.mcu_flasher_build_cache`); a user's skill of the same name is never overwritten.
No `CLAUDE.md`: Claude Code reads `AGENTS.md` when a project has none. The codebase
itself never gets sketch skills; its tracked `.agents/skills` copies are refreshed from
`_sketch_skills()` by hand. Windows starts each assistant through `dedicated_AI.py`,
Ubuntu through `prepare_context`; both regenerate first. Verify `verify_ai_agents.py`.

**AI Changes.** Each AI session is its own bold section (Session → prompt → file), with
"Other changes" and "Earlier sessions" after it. `PromptInputTracker` starts a new session
on `/new`, `/clear`, `/reset` or `/resume`, on a restart, when `follow()` sees another
process and, on Windows, when `follow_run(run_identity(pid))` sees a new child of the cmd
loop; it writes `session`/`sessionStarted` to `ai_prompt.json`. `ai_review`
stores `sessionId`, `sessionStarted`, `sessionSource`, `sessionAgent` and `groupPrompt` on
each record, and the backups carry them as `AI-Session*` headers (`parse_edit_header`).
Group and session rows are never the selection: one click opens or
closes them (`setExpandsOnDoubleClick(False)`), the previews keep the last file row
(`_card`), and right-click offers **Revert session** or **Revert prompt** (`_session_menu`,
built separately so checks can choose from it). Titles name the coding CLI: `PromptInputTracker(agent=...)`
writes `agent` to `ai_prompt.json`, `ai_review` keeps `promptAgents`, and a terminal names
its CLI by executable (`assistant_process_agent`; Hermes runs as Python, so only the
assistant pane names it). Verify `verify_ai_changes.py`, `verify_ai_revert.py` and
`verify_prompt_sources.py`.

**Assistant text size, serial colors, Frost White.** Settings › AI Assistant stores
`shared.ai_assistant_scale` (75–200 % of 12 pt; the monitor font never changes it). Both platforms apply it live
(`ai_assistant_scale_changed`). Windows puts the computed font size in the owned
tool session directory before the helper starts and sends later changes to xterm
as WebSocket controls. Fit once at the new size without restarting the PTY.
Post native view sizing and visibility together without activation.
The Serial Monitor paints the 16
system colors from `ansi_sgr.DEVICE_PALETTE` (`styled_format(..., device=True)`), so
normal/bright and black/white backgrounds stay distinct; the Build Console keeps the
theme's semantic inks. `main.core.theme.DEFAULT_THEME` is Frost White (`"light"`) until a
theme is saved, in the workspace, Settings' Reset and the Bootstrap, downloader,
terminal and Windows assistant windows. Verify `verify_ansi_styles.py` and `verify_controls.py`.

On Windows, the agent chooser keeps an activity indicator below the list
through download, install and verification. Run the Hermes vendor installer
with a clean Python environment, hidden PortableGit extraction and streamed
output. Verify the launcher before reporting completion and honor cancellation.
OpenCode discovery prefers the shell command and matches only the actual CLI
in process inventory. On every desktop OS, Auto Mode keeps the review bar and
its toggle hidden. AI Changes retains decisions and pending conflicts or errors.
Verify with `verify_ai_agents.py`, `verify_assistant_startup.py`,
`verify_ai_changes.py` and `verify_editor_review_ui.py`.

**Each theme's own glass and outlined buttons.** `main.core.theme.glass_material(mode)` gives a
theme's `tint`, `spec` (caught light), `edge`, `shadow` and `caustic` (its CYAN). Sheets
(`glass._sheet_for`/`_shadow_for`), `glass_tokens`, `liquid_button_sheet`, the editor page's
`--sheet*`, `--btn-*` and `--ai-bar*` variables, `page_surface` and the agent list all draw
from it: smoked blue, white frost, sea glass. A button's outline runs on every side
(`button_rim`, `button_spec` on top, `button_floor` below); its caught light is the first
stop of its gradient (`_liquid(..., spec)`), never the top border, because on Frosted Light a
white top border on a white sheet vanished and read as something covering the button. The
same applies to the page's `--btn-top`. A tint change moves `_GLASS_WORST`; let
`verify_glass.py` tell you the new values. The assistant list draws each tool's icon from
`src/assets/icons/agents/<id>.svg` (LobeHub icons, MIT; one-colour marks take the theme's
ink) in a glass tile, falling back to the socketed chip when an icon is missing. Rows carry no
tooltip (no hover card); one click on a row starts that agent (`start_requested`, no Start
button), and right-click (`row_menu`) offers **Uninstall** for a found, non-built-in agent:
`AgentPicker.uninstall` plans on a worker with `src/modules/agent_removal.py`, which removes
only layouts it recognizes, inside home, the agents folder or LOCALAPPDATA, closes the agent's own
programs, keeps settings and sign-ins (`~/.claude`, `~/.codex`) and runs npm's or Homebrew's own
uninstall for theirs (December 28 above); the question defaults to Cancel. The board's silkscreen reads "AI CLI" in a 44 px top strip (`_HEADER`) with the 24 px
circled i (`_InfoMark`) centred in it. A click opens `_Disclaimer`, a sheet over a veil that
covers the whole list: a red "Disclaimer" heading (`themed_log_colors(mode)["error"]`) and
`disclaimer_text()` with its purpose lines in bold, every listed tool and its owner built from
`AGENTS`. Its close mark, Escape, Enter or a click on the veil puts it away; Tab stays on the
sheet, the arrows and page keys scroll its text, and hiding the list closes it. `AgentPicker` checks `ai_agents.internet_available()` on its worker
after detection; offline, `AgentChooser.set_online(False)` replaces the list with a notice and
"Try again", and the picker rechecks every 8 s. Verifiers that build an assistant panel patch
`internet_available`, so no check touches the network. The project selector and Settings use
the same tokens: primary actions are accent glass (`accent_*`, `TEXT_BRIGHT` ink), never
`BTN_COMPILE` blocks; Settings buttons use `liquid_button_sheet` and its groups a lit sheet
with `sheet_spec` on top. The project selector's Cloud section (`cloud_sketch_panel.py`) is the
same liquid glass: glass inputs with selection colours, a list with hover and selected rims,
`liquid_button_sheet(mode, "glass", radius=11)` buttons and an accent `cloudPrimary` button.

**Menu entries (owner, December 23: every Bootstrap lists all three programs).** On Windows, the Bootstraps of
Main, Lite and the Simulator call `start_menu.ensure_entry(root, name=...)` for each of `start_menu.PROGRAMS`.
It runs `src/modules/start_menu.py` in a child process (standard library only), which writes the shortcut to the
user's Programs folder (FOLDERID_Programs) with that program's launcher, icon and app ID, so Windows Search finds
it. It is written beside as `.partial` and replaced in place; a failure is a warning, never a stop. Verify
`verify_start_menu.py` and `verify_user_install.py`.

**Hover cards say only what the screen does not (owner, December 23).** No tooltip repeats a caption or a row.
`main.qt.theme.tips_only_when_cut(widget)` gives a list or one-line label its full text on hover only where that text
is cut; Lite's rows do the same through `galley.elided`. Keep a tooltip for an icon without a caption, a shortcut, the
reason a control is off, or a consequence. Verify `verify_tooltips.py`.

**Actual Board for every family.** ESP chips are read by esptool (`_probe_chip_info`, plus
the USB bridge row). Every other board goes through `_probe_board_details` in both upload
paths, which calls `main/core/chip_probe.board_report`: AVR `arduino`/`stk500v1` loaders
(Optiboot) are asked over STK500v1 and `wiring` loaders (Mega) over STK500v2 for the
signature and version, after the usual DTR/RTS reset, within 2.5 s, and are left running
the sketch; the signature names the part and its memories (`AVR_PARTS`). Any port adds its
USB bridge/device (`USB_DEVICES`) and serial number; other families show their definition's
chip, clock and memory, marked "(board definition)". When an AVR loader does not answer,
`UploadLog` builds the table from avrdude's `Device signature` line with the USB rows in
`chip_extra`. Verify `verify_chip_probe.py` (simulated loaders; never a real port).

**Tooltips.** Qt parents a tooltip to the hovered widget, so a panel's `QLabel` rule (often
`background: transparent`) used to strip it to a bare black or white box. The app style's
polish gives every `QTipLabel` its own `tooltip_sheet(theme)` (selector `QToolTip, QLabel`,
which outranks both; Qt resets the sheet to `/* */` on each show and polishes again, so it
compares contents) and a translucent background for its rounded corners. Verify
`verify_tooltips.py`.

**One default theme.** An unset, empty or unknown theme is `DEFAULT_THEME` (Frost White,
`"light"`) everywhere: `get_theme_settings`, `_palette_key`, `_detect_system_theme`'s
unknown result, Settings' combo and its Reset, and every `Theme.active_theme` fallback.
Never write `or "default"` for a missing theme; only an explicit "dark" means Smoked Blue.
A fresh profile's Settings must show the theme in use, or Save switches it
(`verify_fresh_theme.py`).

**Baud menus are the Arduino IDE's.** `MONITOR_BAUD_RATES` in `main/core/constants.py` is
`ARDUINO_IDE_BAUD_RATES` (300 … 2000000, as arduino/serial-monitor offers) plus 1500000, the
one rate the user chose to add; the toolbar, Serial panel, Lite's `preferences::BAUD_RATES`
and Lite's worker match it exactly (`verify_baud_rates.py`). Never add any other rate, or a
rate to one menu alone. ESP upload speeds are the separate `ESP_UPLOAD_SPEEDS` (115200,
230400, 460800, 921600, 1500000, 2000000, capped by `MAX_UPLOAD_SPEED`); choosing
`UNCOMMON_UPLOAD_SPEED` (2000000) asks first, calmly, and No keeps the previous speed. Boards
such as the Arduino UNO keep their own upload speed. Main and Lite behave alike.

**Following logs keep the end through resizes.** `LogFollow` (`main/qt/log_follow.py`) treats a
viewport resize of a following view as Qt's own move: a new width rewraps the text and Qt keeps
the top line, which once stopped Bootstrap's summary (and any wrapped log) short of its last
lines as if Auto-Scroll were off. `_keep_end_through_resize` holds the follow until it settles at
the end; reader input (`actionTriggered`, wheel, keys, a held bar) ends the hold. Verify
`verify_controls.py` (`test_a_following_log_keeps_the_end_when_its_width_changes`,
`test_bootstrap_keeps_the_last_line_in_reach`).

**Bootstrap heals an interrupted board stage.** `src/modules/bootstrap_recovery.py` keeps a
safe point (`<core>/.mcu-board-prep.json`: owner and each child by PID and creation time).
Before the store lease, `stop_leftovers` ends a dead owner's children (identity and command-line
checked); inside it `heal` removes `_tmp_installing*` and scratch, sets damaged tools/platforms
aside in `.mcu-recovery/` (never metadata-less libraries), deletes `Boards/.extracting-*` and
the readiness markers, and keeps `.part` downloads. A failed board-pack attempt heals with
`force=True` and runs once more; `finish` clears it all after `finish_bootstrap`. Board cores
unpack under `.extracting-<name>` and are renamed when complete; a legacy folder missing
files of its archive (`_archive_tree_present`) is not certified, and an uncertifiable one
gets a fresh verified copy beside it instead of stopping Bootstrap. Verify
`verify_bootstrap_recovery.py`, `verify_bootstrap_arduino_sources.py` and
`verify_bootstrap_interruption.py`.

## November 14: shared prepared resources and short portals

Lite's first native entry dispatches the shared Bootstrap with `--lite`, which
opens Lite with `--from-bootstrap` after successful setup. Prefer the main
prepared environment (Windows env/ before src/_python); never bypass repair when
it is missing. Preserve the destination through updates and persistent-install
handoff. Read main native board manifests and its configured downloaded resource
location before Lite environment redirection. Unresolved Arduino rows cannot
erase exact bundled/native targets or restore an invalid legacy board default.
Resources lists downloaded board definitions and both apps' installed libraries,
framework libraries and sample source files, including ZIPs without extraction.
Use one cancellable latest disk reader, opaque inventory IDs and bounded batches.
Keep the native read-only sample viewer's syntax/search caches, selection/copy,
Ctrl+F/F3/Shift+F3 and short-screen scrolling without a WebEngine/Qt5 dependency.
Main and Lite use one physical native package store for platforms, frameworks,
tools and installed libraries. Already prepared targets use shared reader leases;
only missing-package/library installs reserve the writer gate. Coordination lives
inside the physical core, with legacy event-root markers retained for old windows.
Builds in both products can run together. Main dependency discovery honors the
configured library location too. Lite checks its headless/portal runtime without
WebEngine or LLVM, and may reuse an owned installed runtime without executing an
older launcher that cannot parse --lite.

Consolidate old Lite packages only under engine, worker and package activity
guards. Verify complete inventories and file bytes before removing duplicates;
move unique packages, keep differing contents side by side and verify staged
cross-device copies before retiring their source. Preserve settings, projects,
recovery history and unknown content. `Package files:` updates use one progress
key per package, preserving ordinary compiler diagnostics. Verify shared_store,
package_jobs and lite_launch in owned fixtures. Run consolidation off the command
thread as part of Lite's start: no Stop, and closing the window ends it safely.
Retain the startup sketch and the last board until the worker is idle, then
dispatch each once.

Developer Access aligns the three equal-width filters with Search at laptop
widths and measures a shared height from the styled controls. Give count tiles
consistent insets inside the painted ribbon. Short portals scroll the whole
dashboard while keeping metric and ticket-reading minima.
Verify half-laptop geometry, short scrolled cards, resources, Lite Bootstrap
routing, real compiler reuse and renderer captures in owned fixtures.

## November 14: Lite windows, modal dialogs and shared ports

Lite allows several windows over one state directory. Each worker holds
`workers/<pid>.lock` for life and keeps scratch under `sessions/<pid>`; stale
sessions are removed only for workers whose lock is free. The backend snapshot is
refreshed under `engine.lock` only when no other worker is alive, and its manifest
is written last so others reuse only a complete copy. `packages.lock` serializes
board preparation and library installs (Stop ends the wait), and
`developer-access.lock` keeps one portal across Lite windows.

Sketch ownership uses the backend's `set_active_sketch_dir` in Lite's own
registry; the port poll also publishes `sketches.open_elsewhere` so recents are
marked before a window is launched. Another sketch opens through
`desktop::open_window` (`--project`, one literal argument; the child is reaped).
Serial ports are shared across products: `main/core/config.py` reads the other
product's live instances through `_peer_instance_registries()` (main: Lite's
state `settings.json`; Lite overrides it with the main per-user and portable
configs). Each product writes only its own registry. `claim_serial_port` holds
its own settings lock and only tries the peer's, retrying with backoff inside a
3-second budget, so the two apps cannot deadlock. Close releases port and sketch
claims before slower backend cleanup.

Port claims are first-come on Ubuntu and Windows. `_clear_disconnected_port`
keeps the claim and records `_returning_port`; when the device returns,
`_restore_if_returned` calls `_restore_returned_port` (main reselects and
reconnects; Lite's backend override only reselects). Releasing a claim on disconnect let a USB drop
hand the port to the other app until the board was replugged. The monitor loop
republishes `annotate_port_owners` lists when other windows' claims change, the
toolbar disables ports marked occupied, refusals use `port_owner_window` and
`_start_serial_monitor` refuses a port another window holds. The toolbar
annotates ownership when its dropdown opens (`_port_claims` checks only the
PIDs that hold a port, directly, so it is cheap on the GUI thread; raw
`_last_known_ports` carries no marks). Held rows are disabled items;
`_on_port_changed` checks `port_owner_window` before `select_port`, and a
refusal restores the backend's real selection or none (`setCurrentIndex(-1)`),
never row 0, then regrays the list.

Ubuntu All Apps also lists MCU Lite (`install_desktop.lite_desktop_entry`,
file `dev.naph.mcuflasher.lite.desktop` matching Lite's Wayland app ID, icon
`mcu-flasher-lite`) and MCU Simulator. `register_completed_installation` writes all three after setup, and
`launch.py` calls `refresh_menu_entries` at every start, so a missing entry comes back. Both touch only the owned
installation. The Simulator's setup calls `install_desktop.register_programs`, which leaves the entries of
another copy that still exists. Install icons through `install_icon`: GTK/GNOME Shell rescan a user
icon theme only when `icons/hicolor` itself changes, so a real icon change bumps
its timestamp (as xdg-icon-resource does). GNOME never re-matches an already
open window, so a Lite window opened before its entry keeps a generic icon until
reopened.

Project, board and Resources dialogs are modal: `modal_dialogs()` paints the
backdrop and makes the top open window egui's modal layer (board picker above
Resources). Use `picker_window` to fit the full frame and `action_row()` for
buttons. Board results and recent sketches scroll independently of their
confirmation controls. Parent the asynchronous system folder chooser to the
Lite window. The worker resolves and validates folder or source-file requests
before returning a canonical folder for an independent window.

Build the Ubuntu launcher with `cargo zigbuild --target
x86_64-unknown-linux-gnu.2.39` (the private `.tools/build-runtime`); a plain host
build on a newer distribution raises the glibc floor. Windows cross-builds use
the private `.tools/sysroot` MinGW toolchain.

## November 14: Lite screen fit, visible portal and cancellation

Lite applies native egui scaling once and fits on monitor/scale changes. Keep
Stop visible in idle and busy states; worker stop_state supplies enablement and
reason-specific tooltips, with immediate operation-phase updates and backend
revalidation. Never enable it for a portal, catalog refresh, Lite's own start,
cleanup or protected firmware write/restart. Pack entire action scopes before custom painting; wrapped
scopes cannot move already-painted children. Reserve solid scrollbar gutters and
card-shadow clearance, keep the monitor rim inside both scrollbar budgets, and
use narrow Monitor/Sketch & Connection views. Short monitor layouts and bounded
project/board/Resources windows scroll while preserving logs and fonts.

The borrowed Windows backend installs a subprocess hiding hook. Lite's owned
Developer Access helper must explicitly use STARTF_USESHOWWINDOW/SW_SHOWNOACTIVATE
beside CREATE_NO_WINDOW; Qt's isVisible alone cannot prove its HWND was shown.
Wait for actual native visibility before Ready, validate the venv descendant,
and dispatch activation only after the owned foreground grant succeeds. Reopening
preserves maximized state. Main Developer Access is an independent modeless
window with workspace lifetime ownership; create/edit/settings and notices use
nonblocking window-modal open() only to that portal, so the main workspace stays
usable. Do not introduce nested exec() callbacks or application-modal notices.

Lite library search uses python/registry.py's fixed endpoint in the cancellable
tool runner with a 30-second absolute budget and bounded metadata. Stop shares
the result/success and action-handoff lock. Assign suspended Windows tools to the
shared owned Job before resume; retain POSIX leader identity until owned group
retirement, including exited redirectors. Never taskkill an unverified PID.
Bootstrap's disclosure names the other view: Technical details / Activity summary.

Run Lite Rust checks/strict Clippy, worker/preparation/history/developer checks,
actual renderer previews, plus main runtime, controls and owner_tickets. Native
renderer previews use owned Xvfb or isolated Windows Actions only. Distinguish
native host DPI from the 100–200% simulated widget matrix and native Qt scales;
Windows Server, Windows 11, mixed monitors and physical USB remain separate gates.


## Lite Windows interactions

Lite remains a separate Rust/egui application in LITE-MODE, with its existing
paper/charcoal/yellow neobrutalism rather than the main workspace's glass.
Use the main board picker's 48-pixel logical rows, left-aligned title/subtitle,
bounded truncation, recent grouping and explicit Select Board confirmation.
Count completed logo pointer releases once per egui frame, including batched
input and layout retries. Reuse the current main portal in an owned private
helper with readiness acknowledgement, exact-PID Windows foreground permission
only while Lite is foreground (resolve venv redirectors to a verified owned GUI
child), and accepted-close shutdown without buffered
stdin daemon locks. Verify actual helper processes with mocked accounts/vault/
network, fractional-scale row geometry and the isolated Lite Windows workflow.
Native Windows Server evidence does not qualify Windows 11 or physical USB.

## November 13: Assistant loading and ticket creation/deletion

AssistantLoader shows plain status text without elapsed seconds. Its single-shot
timer only schedules slow-start help; preserve that help, startup-output access
and the parsed-screen readiness gate.

Windows keeps the native Qt loader above its fitted WebView. The embedded page
reports the first interactive paint separately from readiness and leaves the
startup card to Qt. Restart covers the terminal with the same card.

Workbench reuses exact source analysis for unchanged root files, invalidating
GPIO resolution when declarations or include relationships change. HTML Reload
waits for a fresh snapshot. Schematic builds only while selected: `WiringPane` lays
the parts out in one column and on both sides of the board (`WiringScene(both_sides=True)`)
and shows the one that fits the pane larger. Terminal rows stay halfway between board pin rows.
`drawing_theme()["wires"]` colors the signals; the ground color is never a signal's. It paints pointer
updates once per frame and releases its browser when hidden and any PNG export
has completed. Load the bundled Wokwi elements only for its two board drawings.

Developer Access creates tickets only in CreateTicketDialog. Do not reintroduce
the inline dashboard form or create a card before a successful save. Ignore
duplicate save submissions while the request is active. The portal verifier
must drive the real dedicated dialog, including cancellation and failed saves.

Successful ticket snapshots, including Firebase null, honor remote removals.
Only a cloud creation explicitly marked `_pending_create` in its account cache
may be missing remotely and still sync. Strip that marker from UI/HTTP data and
clear it after acknowledgement. Reads/merges, create, update and delete share
the serialized ticket-change lock; never launch detached cache-upload threads.
Cloud deletion requires a successful server response before removing its cache
row; failed requests keep the cache and restore the card with a warning. Verify
owner_ticket_service (two-device and last-ticket deletion, pending creations),
owner_tickets (dedicated forms, draft/cancel/save/card behavior) and
assistant_startup with isolated persistence, vault and HTTP fixtures.

## November 12, later: Ubuntu Bootstrap window, updates without questions

Why: an All Apps launch took about three minutes. The installed copy's own (old)
updater cloned 16 MB silently; a second launch started 37 s later, found its
checkout runtime missing libclang, opened a terminal and forwarded to the
installed copy, which cloned the same 16 MB again. Steady-state launch is about
1 s (runtime check 0.6 s beside a 0.5 s GitHub check).

Updates: `_cached_git_source` lists the commit's files once (`_tree_files`).
Paths an update preserves (`_never_installed`: installers, index_json, local
settings, about 9 MB) are left out of the download and of the checkout (non-cone
sparse patterns written to `.git/info/sparse-checkout`; `ls-files` still names
them so `install_staged_source` preserves the local copies). Without a kept
checkout, `_seed_installed_contents` hashes installed files and stores (`hash-object
-w --no-filters --stdin-paths`) those whose bytes are the commit's own blob, so
only changed files are fetched. Measured over this link: bedaaa3 → d4aceda 7.6 s
(905 reused, 15 fetched) versus 68 s without the sparse exclusion and about 97 s
for a full clone. `_exclusive_update` (flock/msvcrt on `update.lock` in the state
folder) serializes `apply_source_update`; a waiting launch reports it, then
returns `strategy="already-installed"` when the record names the candidate.

Windows: updates are always on. `run_update_checks()` installs what it finds
without `ask_update` (removed from `BootstrapGUI` and `BootstrapDialog`) or the
restart message box, and Bootstrap has no Skip Updates box; a saved
`skip_updates` from an older version is ignored. Only `MCU_FLASH_GUI_SKIP_UPDATES=1`
(offline deployments) skips them, rechecked before each install. `_pip_latest_version`
asks PyPI twice, 2 s apart (the VM's NAT network once dropped esptool's one request and
the user read "esptool: could not reach PyPI" as esptool not found); a failed check names
the installed version ("esptool 5.7.0 is installed, but its update check failed: …"). Verify
bootstrap_updates and controls.

Ubuntu window: `direct/ubuntu/bootstrap_window.py` runs `BootstrapDialog` on the
private runtime and displays JSON lines from the launcher:
the dispatcher names plus `finish`, `cancellable`, `subtitle`. Closing works
while cancellable (a download: the client sees the exit as Cancel after
`STARTUP_FAILURE_SECONDS`) or after finish; a failure stays open; success closes
after 700 ms; end of input closes. `direct/ubuntu/bootstrap_view.py`:
`BootstrapWindow.open` (needs a display and `PySide6/QtWidgets.*so` in
`.venv-linux`), `hand_over`/`adopt` keep it across the post-update exec through
`MCU_FLASHER_BOOTSTRAP_WINDOW=fd:pid` (`os.waitpid` works because run.sh execs),
`run_logged` runs setup.py with stdin closed (pkexec for apt), a run log in
`logs/` and `── [i/n] Stage ──` headings from `setup.py`'s `announce`.
`run_logged` sets `PYTHONUNBUFFERED=1` (a piped Python child otherwise held setup output in 8 KB
blocks, so Linux Mint's window lagged minutes behind) and feeds decoded chunks to `SetupOutput`,
a `bootstrap_output.PackageOutput` subclass: PlatformIO, pip and apt share Windows Bootstrap's
live progress row (`update_block`/`clear_block`), pip's "Requirement already satisfied" lines
become one count, and the run log keeps every raw line. Keep `_show_line` for stage tests.
`launch.main` adopts first, otherwise opens the window on every icon start, in Main and Lite
(owner, December 23), and logs each check in it (`available_application_update(report=)`, `show`);
it forwards a portable copy to `owned_installation_elsewhere()` by exec with `--desktop`.
With no private Qt yet (a first run), `open_first_run_window` installs the
per-user copy, runs `setup.py --window-only` (system prerequisites through pkexec,
the venv and `requirements-window.txt`: PySide6 Essentials only, same bounds as
PySide6) behind a pulsating zenity window, then opens the Bootstrap window there
and forwards with it. It does nothing without a display. The terminal is only the
fallback when that fails; a forwarded terminal launch keeps `--bootstrap-window`
(`forward_to_installation(..., terminal=True)`). Launcher fixtures must patch
`owned_installation_elsewhere`, `BootstrapWindow.open`, `.adopt` and
`open_first_run_window`: this account has a real installation.

**Setup windows have no title bar** (owner, December 23): `main/qt/frameless.py` removes the frame, rounds the
corners at the end of `paintEvent` and moves the window with the pointer; Main, Lite and the Simulator's setup use it,
`bootstrap_holding_window.py` and `SIMULATOR/launcher/windows.cs` do the same with native calls. A stylesheet
background is not drawn on a translucent top-level window, so paint it. Escape never hides a running setup, and a
failed one shows **Close**. Verify `verify_ubuntu_bootstrap_window.py`.

**The project selector looks the same** (owner, December 25: "for ALL APP (LITE, MAIN, & SIMULATOR) make the window
undecorated and have it on rounded [edge]. Just like the bootstrap"): `ProjectDialog`, which the Simulator's
`ProjectPicker` inherits, calls `remove_frame(self, resizable=True)`, so its edges still resize it (`edges_at`), and
**Close** at the bottom right stands in for the title bar's. On X11 without a compositor `frameless.py` cuts the window
itself (`blends_windows`), because transparent corners would be black there. In Lite the selector is a panel inside the
main window: `frameless_picker_window` in `LITE-MODE/src/ui.rs`. Verify `verify_projects.py`.

**A missing program comes back** (owner, December 23): every start calls `app_update.restore_missing_programs`, which
compares the folder with `PROGRAM_FILES` and downloads this copy's own recorded commit in a detached process, adding
absent files only (`RESTORES_A_DAY`, never in a Git checkout or with updates off; log `restore-programs.log`).
Main itself is restored by the Simulator's `bootstrap.py::check_folder`, its `launcher/windows.cs` and Lite's
`src/restore.rs`. Verify `verify_app_update.py` and the Simulator's `test_bootstrap.py`.

Quick board stage (Windows and Linux): setup passes `offline_bootstrap.py --auto`,
which decides in the private runtime (system Python cannot import PlatformIO, so
its old `ready()` check was always false and every repair re-ran the complete
preparation). Without Offline Mode or an explicit plan it runs `--catalog-only`:
SCons, platform definitions (`skip_dependencies`), the board list, the plan's
libraries and `.mcu-catalog-ready.json`; `board_store_ready` and Windows'
`startup_ready` accept that marker unless Offline Mode is on. A fresh Linux Bootstrap
took 55 s here (was 30+ minutes for 6.2 GB of every ESP32 variant's toolchains);
Windows ran the complete preparation until December 24 (28 to 46 minutes, or never:
see Board packs). Compile/Upload threads start at
`_compile_requested_entry`/`_upload_requested_entry`, which run
`_prepare_target_tools` before the guarded worker takes its package lease:
`src/modules/target_packages.py` in a clean child (workspace runtime variables
removed), a read-only pass under a use lease, then the writer lease only for
missing packages, concurrent archive downloads, and a per-target stamp in
`.mcu-targets/` checked with a few stat calls. Measured first use: Uno 8 s, NodeMCU
17 s, ESP32 Dev 68 s (4.2 GB: espressif32 8.0.0 requires both toolchains and the
debuggers). Verify target_packages. Verify ubuntu_launcher, app_update and
`verify_ubuntu_bootstrap_window.py` (private runtime, offscreen, `--render-dir temp/...`).

December 15: quick mode also prepares every board of `FULL_COVERAGE_PLATFORMS` (espressif32) with
`prepare_every_board` (owner's ask: every ESP32 board in the index, not a selection). On 9.0.0 that is
342 Arduino boards in 8 package sets, about 418 MB more to download (c3/c5/c6/h2/s2/s3 libs 4.0.0
and tool-dfuutil-arduino), about 1.6 GB on disk; configuring all 342 takes about 2 s once packages
exist. Each board is stamped for its manifest protocol and for '' (the app's `upload_protocol` is
empty when none is chosen, `_prepare_target_tools` looks up that stamp). Three failed boards stop the
pass; the rest prepare on first compile. `CATALOG_SCHEMA` 3 makes earlier installs run it once.

Board packs (December 24): PlatformIO's registry refuses a network that downloaded too much (HTTP 429, "try
again in 24 hours", counted at `dl.registry.platformio.org`), so first starts behind one shared connection
ended in "Setup aborted". Board tools now come first from this repository's `board-packs` release: 7
`.tar.zst` files per system (Windows 596 MB, Linux x86-64 617 MB, four of them shared) instead of the
registry's 2 GB, with 44 unchanged packages, pinned by size, SHA-256 and contents in
`direct/board-packs.json`. `src/modules/board_packs.py` chooses the packs that hold something the store lacks,
fetches them in ranges over 6 connections, unpacks while they arrive (equal files are hard-linked), checks the
whole pack and only then hands each package to PlatformIO's own installer. A stopped download continues. The
registry still serves what no pack holds, ARM Linux toolchains, Python without Zstandard (before 3.14) and a
pack that cannot be fetched. Packs marked `keep` (rare AVR boards' tools) stay packed in `.cache/board-packs`
for their first compile. After a platform update or a new `DEFAULT_TARGETS`: run `direct/build_board_packs.py`
once per `--system` (its docstring has the command; it keeps published packs that still fit), upload the new
files to that release, then push the manifest. Never replace or delete a published pack (older copies pin it)
and keep that release out of "latest" (`--latest=false`); the release `latest` keeps its two assets.
`missing_for_boards` must name each board's own upload protocol, or `tool-openocd-esp32` is missing from plan
and packs. A platform.py may also choose packages by the running system (espressif32: GDB 11.2 on Windows,
12.1 elsewhere), so the builder loads each one as on its `--system`. Never fetch packages from the registry in
a loop to test: it counts against the user's network. Verify `verify_board_packs.py`.
Bootstrap has no Start menu or All Apps entry of its own (owner, December 16: it always comes with the app
and Lite). `start_menu.PROGRAMS` names the old shortcuts to remove, such as "MCU Flasher Bootstrap.lnk", and
`install_desktop.remove_bootstrap_entry` an old `mcu-flasher-bootstrap.desktop` (from
`register_completed_installation`). Run from a network share, the shell
draws no icon from it: `start_menu.local_icon` copies the .ico to `%LOCALAPPDATA%\MCU-Flasher\icons`. Start
and Search keep the icon an app ID had when first seen, through SHCNE_UPDATEITEM (seen on the VM: Lite, with
no app ID, took the new icon; MCU Flasher stayed blank), so `write_link` deletes a shortcut whose
`read_link(...)["icon"]` differs, sends SHCNE_DELETE with SHCNF_FLUSH, waits 3 s and writes it anew
(SHCNE_CREATE). The CH34x messages say `LAUNCHER\WINDOWS.exe --repair`. Verify
`verify_target_packages.py`, `verify_user_install.py`, `verify_start_menu.py`.
Same day: `bootstrap_package_recovery._tree_signature(sync=True)` makes a staged package durable
with one Linux `syncfs` (`_SYNCFS`, via ctypes) instead of a fsync per file and directory. On
Mint's 5400 rpm laptop disk the per-file commits took about 5 minutes for the esp32s3 libs
(~14k files); with syncfs the c6 libs took about 45 s. Windows and a libc without syncfs keep the
per-file path (`_SYNCFS is None`). Verify `verify_bootstrap_package_recovery.py`.

## November 12 follow-up: small-screen toolbars, visible updates, faster Ubuntu launch

Toolbars: on a half-width 1366×768 window the build actions sat 8 px from
Project and 30 px from the title, Actions alone had no mark, and Controls' two-row
short layout (mode 4) floated the upload speed in the middle of the options'
column. `_BAR_GROUP_GAP` (12) is now part of every candidate's budget, so a crowded
row picks a shorter title; `_balance_spacers` centres the actions only while both
gaps reach `_BAR_GROUP_GAP_WIDE` (48) and otherwise splits the spare width evenly.
Compact Actions carries `details`. Mode 4 uses three columns: the port spans two,
the speed sits right-aligned in a column set to its own width, and the port field
loses its 420 px cap there. Verify toolbar_sizing, responsive, controls and
`verify_monitor_matrix.py --all`.

Source updates: a shallow clone is about 16 MB, minutes on a slow link, and it ran
silently (stderr captured), invisibly for All Apps launches. `apply_source_update`
now keeps a verified blobless checkout in `<state>/source-cache`, claims it by
rename, fetches the exact commit (`--filter=blob:none --depth 1`), lists missing
contents with `rev-list --objects --missing=print` (no lazy fetch) and downloads
only those with a `--stdin` fetch, then rewrites every file from Git's objects
(`checkout --force` after clearing the tree, `clean -ffdx`). A depth-1 fetch alone
re-sends the whole tree; measured, it moved 15 MB for a 33-file change. Against
GitHub, fe14fe3 → 18dd73e fetched 13 files (0.37 MB) in 1.7 s versus 97 s for the
first download. Git's own wording classifies `_NetworkFailure` (DNS, connect, RPC,
TLS phrases; never a bare "ssl", which matches folder names): the small download is
retried once, then the update waits for the next launch and the kept checkout is
returned. Only other failures fall back to the plain shallow clone, which a broken
link would only repeat at 16 MB.
`_git_with_progress` reads git's `--progress` records on a thread and reports
`TransferProgress` (one rising bar across steps, friendly phase names, a 1 s
elapsed-time heartbeat, owned process-group cancellation). Ubuntu shows a terminal
bar (`TerminalProgress`) or, for a desktop launch, a zenity window
(`DesktopProgress`; Cancel skips the update, a window that dies within a second is
not a Cancel); Windows Bootstrap shows a live progress row. The cache is kept only
after a verified install. Verify app_update (real-git `IncrementalSourceChecks`
against a local bare server with partial clone) and ubuntu_launcher, whose
zenity is always a recorder.

Ubuntu launch: `main()` runs `host_preflight` first, then `runtime_problem` on a
`BackgroundCheck` thread beside the GitHub check; it waits for that check before
replacing files and asks again after an update. Installed-copy timings: update
check about 1.1 s, runtime check 0.65 s, GUI to project selector 0.3 s.

## November 12 fixes: GUI stalls, AI review scope and interface size

Stalls: `direct/profile_gui_stalls.py` drives the real workspace (Ghost workflow
fixture, real AI watcher and notification history, mocked hardware) and samples
the GUI thread's stack whenever a 10 ms heartbeat is late; `STALL_SLOW_IO=0.06`
delays fsync/replace like an HDD or sync-root lock. Run it with no display and
compare per-phase totals in `temp/audit/gui-stalls/` before and after a change.
It found: AI Changes rebuilding and highlighting every line on each edit/tab
switch even while hidden; `emit("notification")` rewriting history on the GUI
thread; and GUI reads waiting on `_pending_ai_lock` during journal fsyncs.

Now: `AIReviewManager` publishes immutable snapshots under its lock
(`_publish_locked`, called by every commit/load); `get_ai_edit_reviews`,
`consume_ai_edit_snapshot`, `has_pending_ai_edit`, `has_any_pending_ai_edits` and
`get_ai_changes` read them without the lock. `_commit_pending_ai_edits_locked`
snapshots records and queues them on the shared `_JOURNAL` writer (backup, then
state; newer snapshots supersede queued ones); it returns a commit whose
`wait()` reports the error, which `delete_ai_changes` (a worker) uses. Loads
flush that journal first; `shutdown()` and atexit flush. Large diffs are
computed outside the lock and rechecked against the review revision. Notifications
go through `dbs_create.queue_notification` (one batching writer, bounded queue,
`on_saved` callback) to the open sketch's `.mcu_flasher_build_cache/dbs_notif.json`
via `_notification_history_path()` (cached per sketch, no GUI-thread I/O);
`clear_all_notifications` flushes first. Verifiers that mocked `add_notification`
must also mock `queue_notification`. AI Changes uses `_request_refresh`
(120 ms coalescing, deferred while hidden, `showEvent`/`refresh_if_stale`),
skips unchanged tree/preview rebuilds and highlights `_changed_ranges` (common
head/tail trimmed) with one full-width selection per range.

AI review scope: reviews come from edits observed while the project is open.
`_load_pending_ai_edits_locked(reconcile=True)` dismisses a restored review whose
file no longer holds its recorded AI result (or is missing/reappeared), marks
its cards and stale pending cards `dismissed` with `statusNote`, records a
recovery copy in the backup store and reports it through
`take_dismissed_reviews()` (open_project notifies). It never writes the file.
Rebinding the project the manager already watches does not reconcile, so a
settling edit cannot dismiss a live review. An unreadable file keeps its review.

Interface size: Qt reads `QT_SCALE_FACTOR` once, so a saved size only applies to
a new window. `prepare_interface_size` records `started_scale()`,
`environment_override()` and `restart_can_apply()`. Settings labels Automatic
with `automatic_scale_for(primaryScreen)` (a 24-inch 1080p monitor stays 100%),
stores `interface_scale_auto` when Automatic is saved, and sets
`interface_restart_requested` when the effective size differs from the started
one. The toolbar then offers Restart now → `MCUMainWindow.restart_to_apply_interface_size`
→ `_restart_through_bootstrap(repair=False)` → `restart_workspace.py --reopen`
(normal launcher, `--desktop` on Ubuntu; other windows never block).
Verify with ai_changes, notification_writes, projects, controls, interface_size
and offline_mode. Restart now lives in `ControlsBar`, which has no `_is_busy`: leave
the busy refusal to the window's restart, which says why it cancelled.

After an operation the window switches to the Serial Monitor only for an idle phase
with `success: True` from upload, flash or a reset, and only while the Build
Console's **Serial on Success** (`serial_on_success`) is checked. A missing
`success` is a failure: a compile that fails inside Upload reports none. Arduino CLI
passes `op`/`success` to `_release_requested_operation`. Lite follows the same
payload with its own checkbox on the Build monitor. Verify with cursor, controls,
preferences, build_console, responsive and arduino_fallback.

## November 11 fixes: uploads, restarts, monitor, tickets, tiling and terminals

Uploads: `-t nobuild` never runs the framework script that lists an ESP32's
bootloader, partition table and boot_app0, so uploads wrote only the app and a
board kept its old partition table/OTA choice. `platformio_build_hook.py`
records `FLASH_EXTRA_IMAGES` after a build (`mcu-flash-images.json` in the
build dir) and restores it in the pre pass of a nobuild upload; a recorded image
that is missing fails the upload. esptool progress selects a region from the
first row after `Compressed`/`Wrote` (its running pointer can reach the next
region's address). `direct/verify_upload_images.py` checks the hook and, when
the espressif32 packages are prepared, the real uploader command via `envdump`.

Restarts: `_require_board_restart` attaches the Serial Monitor
(`operation_handoff=True`) and runs `_run_reset_waveform` on its connection
through `_reset_on_live_monitor`. The reader's `hold`/`release` (attached to its
publisher) keeps bytes received during the waveform until the notices are out,
so "Pin reset … completed" never splits a boot-log line. ESP uploads through an
external USB-UART bridge set `MCU_FLASHER_ESPTOOL_AFTER=no-reset`; the hook
rewrites `--after` in esptool's own spelling. Native Espressif USB keeps
esptool's reset. Only uploads (`sketch_firmware=True`) match the monitor to the
sketch's `Serial.begin()`; reset firmware prints at the board default. Manual
Reset attaches the monitor first and never uses a 1200-baud touch.

Monitor baud: `_detect_sketch_baud_rate` prefers `Serial`/`SerialUSB`/
`USBSerial` over `Serial1/2`, reads constants from every root source and
accepts integer suffixes. Board changes call `apply_board_monitor_baud`, which
uses that rate before the board default, off Qt.

Upload log: the Upload Target box holds board, target, port, protocol and
speed; nothing repeats them. "Connected to the bootloader", a `Chip
Information` box, one row per image in flash order (its own `progress_key`),
marked `| verified`, and a summary of Result, Written (regions, bytes), Restart
and time. esptool's erase and verify lines fold into each image's row;
PlatformIO's `[SUCCESS]` banner and an unchanged `Changing baud rate` are not
shown. A silence notice needs 15 s without any output.

Developer Access: deleting a ticket removes only its card (signature-checked
renders, `_tickets_generation` bump against stale live refreshes); card
deletes/updates run without disabling the dashboard. Create/Edit spin
`ButtonSpinner` inside the Save button in place of its icon; `_steady_label`
reserves both labels' widths.

Dropdowns: `PopupMotion.conceal` hides the live list synchronously at Show and
`start` animates one `grab()` image on `_MotionLayer`; the list stays behind a
fully transparent effect (which paints nothing) until rest.

Tiling: on Wayland, where docks go unreported, the half-monitor minimum comes
from `tiling_area_width(width, panels_reported=False)`.

Terminals: Linux `PtySession.exited` and Windows long-poll `/events` close a tab
whose shell ended by itself; failed starts and renderer loss keep their tab.
`src/editor/terminal_links.js` adds link providers, OSC 8 handling, copy/paste
keys, middle-click primary paste and context-menu state; Linux uses a GlassMenu,
Windows right-click copies a selection or pastes the clipboard through the
engine. Bootstrap's arduino-cli update publishes the official release for this user
and verifies the executable's own version; `arduino-cli upgrade` (cores/libraries)
never runs.

## November 11 follow-up: navigation, glass, motion and updates

Navigation: Ctrl+Click/F12 and the context menu's definition commands call
`navigateSourceAtPosition` once per click (the DOM click fallback skips a click
Monaco already reported). Monaco's definition provider returns null: it runs on
Ctrl+hover, and side effects there opened previews and an empty chooser. A
cursor on an `#include` opens that header (quoted includes search the source's
folder first). `installed_library_roots()` lists project `lib/`, workspace
libdeps, the PlatformIO global `lib` and the downloads `Libs` folders; they come
after the recorded build context and are never compiler flags. Byte-identical
copies collapse to one header; one candidate opens directly, several open the
glass list beside the word, none explains itself. The Qt5 sample viewer follows
the same single-candidate rule and paints its preview close mark.

Glass and motion: editor popovers (AI bar, notices, the declaration list, the
definition card and Monaco's hover/suggest/find/parameter widgets) use the
per-theme `--popover` tint with backdrop blur, a lit rim and `.mcu-close` round
close marks. `GlassMenu` gives Qt menus the dropdown material; it disables Qt's
grab-based menu effects and fades only where window opacity exists. Dropdowns
and compact menus fade and slide their contents through `main/qt/motion.py`
while the native window keeps its anchored geometry. Compact icon tool strips
reveal the selected tool's name (`WorkspaceTabBar.set_compact_labels`) only when
the widest name fits. The editor's loading spinner keeps turning in
resource-constrained mode.

Layout: the window minimum keeps half the monitor's width (capped at 960) and
three quarters of its usable height. With the editor detached, monitors stay left
and OpenCode right. Toggle buttons reserve both labels' widths. The AI bar folds
into its toggle after the last pending decision; a new pending edit reopens it.
Settings Save shows a spinner, ignores Escape/close while applying, and restyles
the application once, only when the theme changed.

Updates: records carry `committed_at`; a 404/422 comparison (commit amended or
never pushed) falls back to that date, never to "different means newer". Ubuntu
installations copied from a checkout record its HEAD. Verify with app_update,
user_install, release_sources, source_navigation, editor_features,
editor_review_ui, combo_popups, controls, svg_icons, serial_view and monitor_matrix.

## Input, navigation, saves and installation

Use native_input.py only for owned input clicks or deliberate keyboard focus
moves. Activation/restoration focus events and layout containers never request
a handoff. Verify the destination
process, the exact embedded HWND/child, balanced thread attachments and resulting
native focus. Show/resize/readiness never requests keyboard focus. Give Windows
and POSIX terminal tabs explicit painted close marks and preserve header spacing.
The native Windows fixture runs only in isolated Actions; Windows Server results
leave native Windows 11 verification pending.

Windows parser workers enter an owned job before execution, so venv redirectors
and their descendants retire on timeout; never terminate unrelated applications.
Both editors use the pinned libclang parser in a bounded child process; Qt5 and
Qt6 never share a process. Compile records actual parsing context in the normal
build hook. No target inference, compiler execution or package installation is
permitted for navigation. Keep one locked temporary preview, exact ranges,
ambiguous candidate choices, back/forward history and generation/revision guards.
Monaco language configuration owns pairing; Settings applies editor_auto_pairs
live. Save only root project sources off Qt, atomically compare expected disk
bytes, and clear dirty state only for the exact acknowledged model revision.

Upload reads backend/live-worker/save/recovery state and exposes each blocking
reason. Refresh after save completion; stale display labels are not authoritative.
Developer tickets retain paper combos, centered severity and stable spinner
geometry. Default to newest-created ordering; custom category removal requires
reassignment plus a fresh local/cloud usage check under serialized local changes.
Configured sync roots use local owned build storage. Bounded lock retries preserve
objects and buffers; read-only blocker diagnostics never terminate other programs.
Ubuntu Bootstrap stages verified per-user application sources and prepares the
runtime at its final XDG path. Publish one menu entry only after every setup check
succeeds. Preserve projects, old caches, journals, preferences and failed stages;
reuse owned installs without downgrading them. Verify the new contracts with
native_input, source_navigation, editor_features, file_access, user_install,
owner_ticket_service, library_samples, controls and svg_icons.


For migration continuation, read [CURRENT.md](../../../audit/migration/CURRENT.md)
first, then only targeted reports needed for the current slice. Preserve the
historical audit without rereading every long status/JSON file by default.

Use this skill when developing, debugging, or extending the **MCU Flash GUI** desktop application (`mcu_flash_gui.py`, `main/mcu_flash_gui.py`, `main/qt/`, `main/web_bridge.py`) on Windows 10/11 and native Ubuntu. Ordinary firmware work still follows the live root-sketch boundaries in AGENTS.md.

For explicitly requested assistant delegation, use the local
[`agy-delegation`](../agy-delegation/SKILL.md) workflow for bounded investigation.

## Serial, dropdown and assistant ownership

Normal monitoring uses `main/core/monitor_connection.py`: configure inactive
DTR/RTS before open, disable POSIX HUPCL in pySerial's configuration hook and
retain that policy on baud changes. Clear both idle modem-control bits in one
POSIX ioctl; separate clears can briefly select reset on a two-line auto-reset
circuit. Explicit pulses retain
their individual control-line updates. Reuse a healthy identical connection and
reconfigure baud off Qt. Close does not change control lines. Never reopen a
port merely to release it after failed flashing. Automatic project baud
detection passes `allow_reset=False`; explicit baud changes alone may use the
enabled reset preference. Driver transients at os.open require physical evidence.
Upload/Soft Reset/Hard Reset finish their declared restart in the backend before
success. Check reset results, freeze the target and never use a post-write
1200-baud bootloader touch or a delayed GUI hardware pulse. Native programmers
retain their own run commands.
Always attempt both idle control lines after an intentional pulse, including
waveform failures, while retaining its original diagnostic. Hold the serial
handoff lock during live reset waveforms and reject obsolete baud-reset targets.
Verify actual production paths with
`verify_monitor_connection`, `verify_serial_reader`, `verify_upload_workers` and
`verify_reset_build_cache`, without physical ports or persistence.
A Wi-Fi (OTA) port is an IP address: its monitor is `WifiMonitorLink`, a TCP link to
the sketch's command server on port 5000 with no baud or control lines, opened
outside `_serial_lock` and retried every few seconds while selected. An OTA upload
closes it and reopens it after the board restarts (`verify_ota.py`). A stop cannot
close a link still connecting, so OTA and MicroPython Wi-Fi uploads call
`_settle_wifi_monitor()` after `_stop_serial_monitor()`: it waits until every such
open has been adopted or retired, otherwise the late link held the board's one
WebREPL session or command port and the first upload failed.
A refused connect means the board is up (Upload reaches it) but its sketch serves
no port 5000: the status keeps `reconnecting` and adds `online: true`, which the
main window shows as "No monitor server" (owner, December 16: "Reconnecting"
after an OTA upload read as a board the app could not reach). A fresh start
(selection, Connect, the restart after an OTA upload) says the reason again. A
link that finishes connecting while another action runs retries after it; it
used to report `disconnected` and end the retries.

Every native combo popup gets `main/qt/combo_popup.py` after style polish. Paint
one cached frosted scene in its own clipped popup, with transparent view/viewport,
readable native selection and bounded work-area geometry. Developer Access uses
the explicit paper popup mode, preserving black borders and yellow selection. Do not install global
Python event filters. Verify `verify_combo_popups` and native layout scales.

**Popups on Wayland at an Interface size other than 100%.** Qt 6.11 and newer give the compositor a popup's
field in unscaled units (`QWaylandWindow::setParentControlGeometry`), so at 112.5% lists, button menus, submenus
and tooltips opened at 89% of the way (user's recording, 2026-12-25). `combo_popup.place_by_geometry` gives such
a popup a new native window at its Show event, which Qt places by the scaled geometry; combos, `GlassMenu` and
`theme_tooltip` call it, and a list Qt resizes while open calls `place_again`. Such a window only slides at the
screen's edge, so `_uncover_field` opens the list above when it slid over its field. Give every new popup kind
that Qt anchors itself the same call. X11, Windows, 100% and older Qt keep Qt's own placement. Offscreen fixtures
cannot see it: check on a Wayland desktop (GNOME Shell runs `--headless --unsafe-mode --virtual-monitor`).
Compact Actions/Options share that material and transparent scroll surfaces.
Use translucent/frameless flags before first native show, antialiased alpha
corners and no native square shadow or binary mask. Dispatch compact actions
only after popup deletion, against a surviving owner, retaining live source
button gating. Settings keeps one owned window-modal `open()`, deletes on close
and keeps Auto-Save delay readable and editable without visible spin buttons or
button hit areas. Styled Qt `NoButtons` can collapse the child editor to one
pixel; retain the normal native edit layout with zero-size button subcontrols
and a transparent child editor. Verify actual text width, ordinary mouse editing
and saved values in every theme, alongside repeated open/close, Qt heartbeat,
focus and popup release in `verify_controls` on native Windows.
Installed-package Ctrl+F focuses its filter. The separate PyQt5/QScintilla sample
viewer owns Ctrl+F/F3/Shift+F3/Escape and Ctrl+Click/F12. Never mix its toolkit with
PySide6. Both editors share bounded disposable LLVM parsing in source_navigation.py, using
immutable snapshots and actual selected build context. Follow explicit includes,
keep one locked header preview and exact symbol ranges, discard stale requests
and preserve source buffers/history. Unsupported targets or ambiguous types use
conservative candidates; never guess a compiler context or install on navigation. Verify
`verify_library_samples` and `verify_package_browser`.
Update questions remain topmost until dismissed (including native Windows
fallback). Optional source/component updates always install; only
`MCU_FLASH_GUI_SKIP_UPDATES` skips them, rechecked during probes and before each
optional install. Required repair is independent. Verify `verify_bootstrap_updates`,
`verify_app_update` and native prompt ownership in `verify_controls`.
Keep terminal loader/empty frame selectors scoped to their object names.
The outer horizontal splitter uses explicit compact column minima and ignores
intrinsic horizontal hints. Revealing a tool must not redistribute the editor
and assistant widths, including Windows' first native layout of that tool.

CMD starts through `main/platforms/windows_terminal.py` from local temporary
storage. Keep paths in environment data, delayed expansion off, quoted pushd,
a supervising shell and popd on normal exit. Terminal and Assistant share a
workspace-owned temporary drive per UNC share. Take a lease for each CMD helper
and release the owned mapping after the last user. Verify the current mapping
before cleanup and preserve open files. Never replay terminal input for cleanup.
Verify native Windows `verify_cmd_directory` and ConPTY. Launch the helpers with
hidden consoles, assign them to Jobs before they can start children and wait
off Qt for their retirement. Match the embedded child title and PID, and show
startup diagnostics if the child exits or its view fails to attach.

Opening local/cloud projects keeps a hidden assistant idle. Discard obsolete
discovery callbacks, realign a visible assistant, and start a hidden replacement
only on explicit reveal. The attached editor/monitors remain a left column and
OpenCode a right column at every supported compact/portrait width. Never switch
that attached splitter to Vertical. Preserve detached-editor behavior and buffers.

## Native Rust migration

The shipping application still uses Python/PySide6. Its planned replacement uses
native Rust GUI widgets with Monaco and xterm as embedded components and Rust
application backend services; the native preview is not a complete replacement.
In that replacement, private Python may remain only for approved firmware tools.
The older Tauri application web shell
is a reference prototype. Read `audit/migration/NATIVE_RUST_PLAN.md` for this
requirement amendment and `desktop/native-ui/README.md` for the GTK and Win32
feasibility adapters and their desktop/Wayland/input gates. Never promote fixture
callbacks or library-mapping checks into full backend migration claims.

The user's 21 October platform expansion requires the replacement to cover
Windows 10/11 AMD64/ARM64, Ubuntu 24.04/26.04 LTS AMD64/ARM64, macOS Intel/Apple
Silicon, Fedora x86_64/aarch64 and Linux Mint AMD64. Read
[`PLATFORM_SUPPORT.md`](../../../audit/migration/PLATFORM_SUPPORT.md) for the
architecture assumptions, source gaps, baselines and per-host release gates.
This supersedes the earlier Windows AMD64 / Ubuntu-only migration scope, not
the shipping application's actual support. Keep GTK/Win32 and add native AppKit
with WKWebView for macOS; choose/review bindings before adding dependencies.
Do not claim ARM64 from an x64 build or emulated run, Fedora/Mint from Ubuntu
evidence, or Ubuntu 26.04 Rust coverage from Python CI. Never loosen current
release/tool-host guards as a shortcut: implement and qualify per-host policies,
matching runtimes, drivers, native ownership and setup/repair first. Preserve
unknown/malformed OS refusal and all live cache/journal/sketch boundaries.

Read `audit/PLATFORM_VERIFICATION.md` for the shipping Python platform matrix.
`LAUNCHER/` forwards to the existing Windows AMD64 / Ubuntu AMD64/ARM64 entries;
use native `WINDOWS.exe`, `UBUNTU` and `UBUNTU_ARM64` executable entries, without
`.desktop` shortcuts. `FEDORA` / `FEDORA_ARM64` and `LINUX_MINT` are native
availability notices. There is no macOS entry: macOS is not supported.
Rebuild matching host binaries with `direct/build_launcher_folder.py`; source
is `src/launcher_folder_linux.c` / `src/launcher_folder_windows.cs`. The Windows
GUI entry sends literal arguments through child-only environment fields to the
existing WSH dispatcher, including empty/quoted/percent/Unicode values. Never
replace this with a shell command or loose command-line concatenation. Keep
Linux ELF CPU IDs, PE GUI format and Git 100755 Unix permissions in release
validation; archives must reject extra legacy launcher entries. Verify supplied
binaries before native rebuild checks with `direct/verify_launcher_folder.py`.
For public release preparation, follow the
[hygiene skill](../mcu-flash-project-hygiene/SKILL.md)'s Fresh and distribution
workflow: finish private-runtime integrity checks before removing native runtime
dependencies, then package the intended committed revision. Preserve the complete
private Windows runtime and local settings. A source push or launcher binary does
not establish that the packaged application has passed on every named OS.
Fedora and Mint entries run the real application through their own adapters
and Windows ARM refuses. `audit/PLATFORM_VERIFICATION.md` records what each host has
been tested on; keep that distinction explicit. Native editor component checks do not
qualify application startup, setup, tools, drivers or USB. Current Windows ARM
PySide6-WebEngine wheels lack native browser modules; record capability absence
and skipped rendering, never a host-rendering pass. Use production Ubuntu
`preflight.system_libraries()` for that CPU's CI dependencies and the release's
native Python ABI. Portable Windows WSH forwarding must quote empty,
embedded-quote and trailing-backslash arguments and shield literal percent paths
through preflight/repair as well as final launch. Keep its fixtures read-only,
with tracked descendant cleanup on timeout; archive validation preserves every
launcher entry and executable mode.

Editor syntax adapts the pinned official Arduino Light/Dark colors documented
in `src/editor/ARDUINO_PALETTE.md`, including explicit small-text contrast changes.
Monaco paints nothing over the page's smoked well, and inks hold 4.5:1 at its hardest point;
Solarized retains compatible Dark syntax. Preserve
chosen font family/size, dirty models, undo, tab order, focus and selection;
the native page fallback stays the theme's BG_DARKEST until the glass paints.
Pass initial theme, font and resource options before bundle execution. Share one
initial project manifest and one project-load promise across model loading,
path mapping and font setup. Save before Compile/Upload must await model load
and recovery completion; failed or timed-out saves must remain retryable.
Use the bounded renderer/project-scoped async storage transport for listing and
source reads; strict enumeration must distinguish inaccessible folders from
valid empty projects. Deliver results through queued Qt signals, reject stale
pages/projects and keep one active worker request plus one pending replacement.
Verify `direct/verify_editor_storage.py`, `verify_editor_transport.js`,
`verify_editor_save_readiness.js` and real `verify_editor_startup.py` in all
three themes. Preserve compatibility slots without routing normal cold loads
back onto the GUI thread.
Without an explicit launch project, retain the project selector. Ghost Sketch
requires its own explicit action; disable Qt automatic/default Return dispatch
for selector actions, retaining Space and pointer activation and Existing-field
Return validation. Check delayed save acknowledgements and busy events without
weakening worker ownership or write-phase guards.
Extend existing cached C/C++ grammar identifier rules without scanning source
per edit or losing separate C keywords/comments/strings/raw-string states.
Verify actual rendered spans with `direct/verify_arduino_palette.py` and actual
offline page geometry at five scales with `direct/verify_embedded_viewports.py`.
Terminal padding belongs inside xterm's box so FitAddon excludes it from grid
space; all HTML/body/host surfaces follow configured theme colors.
AI addition/current replacement text is static green; removed original text or
deletion anchors are red. Keep replacement counts/types and decision/revision
authority intact. Red markers may show only bounded read-only original text
with untrusted code-safe Markdown and HTML disabled. Bound successful previews
and total source lookup; mark truncated/exhausted lookups so later hunks cannot
repeat long scans. Verify actual rendered colors/rulers through theme changes
and retained dirty undo/review state with `direct/verify_ai_diff_colors.py`,
plus `verify_ai_line_diff.py` and `verify_editor_review_ui.py`.

Linux PTYs use Qt read/write readiness with no idle polling. Retain bounded
four/eight 4KiB frame work, demand-only cooldown and 128k-character renderer
backpressure. Queued disabled/stale activations cannot bypass the cooldown.
Consumption rearms reads; exact queued input/capability replies remain writable.
Disable/disconnect watches before owned descriptor cleanup; reported watch setup
failure alone falls back to polling. Run `direct/verify_pty_readiness.py` plus
the existing Ubuntu runtime/terminal verifiers without live shells or hardware.

Continuation preference: keep the existing layout/design and glassmorphism when
reliable. If glass is incompatible, unreliable or harms responsiveness, use
ordinary Light, Dark and `system_default` themes (follow OS appearance). This
user-approved fallback overrides earlier glass-surface requirements; it does not
change shipping Python behavior until the native replacement is qualified.

Native compile-input continuation: `core::compile_inputs` and `prepared_target`
provide pinned literal target/config and exact bounded descriptor checks.
`host::compile_fixture` owns create-new staging below the explicit
`temp/audit/native-compile-inputs` fixture sandbox, preserving root C/C++ bytes
and binding the complete declared prepared tree to opaque revocable receipts.
Initial support requires literal `main.cpp`; `.ino` conversion and live project
save/build integration remain pending. Do not treat role labels, descriptor
matches or hashes as complete runtime readiness or immutable execution authority.
The development-only `desktop/firmware-tools` entry is separate from the shipping
Python wrapper; its fake-PlatformIO verifier does not qualify real compiler
execution. The subsequent `scons_compile.py` handoff now validates the exact
PlatformIO 6.2.0 child vector and starts the fixed SCons engine with `-I -S -B`,
then reinstalls package/import/network/subprocess guards before engine import.
Never patch installed PlatformIO. The guarded Popen constructor validates
Windows vectors before serialization; only its exact thread-scoped serialization
may pass the audit hook. The 68 fake-tool checks include a real nested isolated
Python with fake SCons; they do not qualify real runtime/compiler execution.
Keep admitted runtime closure, finite native child lifetime and final-use gaps
explicit. See `rust-compile-inputs.json` and
the tool directory README for exact source/test scope.
`compile_process_probe --self-check` exercises only its fixed self-child roles:
independent bounded stdout/stderr, cancellation/deadlines and owned descendant
cleanup. Linux's processwide subreaper belongs in that standalone fixture, never
the GUI. Windows starts suspended and assigns its private job before resume;
pre-pin running-image identity is still unproven. It cannot consume a staged
tool receipt or execute a compiler. Retain this distinction in CI/audit claims.

`host::prepare_avr_fixture` is a separate owned archive preparer for exact
atmelavr 5.3.0/Uno inputs. Its native caller supplies all four archive digests,
sizes and host classifications. Do not resolve versions from a live store or
reuse the earlier uninvoked 5.1.0 tool-entry policy. The development entry now
requires 5.3.0. Preparation retains refused partial trees and grants no installed
readiness or execution authority. Only the eight recorded local library links
in the exact Linux x86_64 toolchain digest may become independent regular copies;
all other link/special entries refuse. `prepare_avr_probe` consumes only fixed
owned archive paths and performs no tool launch. Keep its local payload evidence
separate from cross-host synthetic archive tests and historical compile receipts.
`prepare_avr_package_fixture` separately emits four fixed native `.piopm`
lookup records only after the caller's role/host size/hash tuples match the
pinned official catalog and actual archive bytes verify. It never admits archive
`.piopm` entries or overwrites existing metadata. Generated paths/bytes enter the
closed inventory and existing limits; complete originals and outputs revalidate.
The original archive-only entry still emits no lookup metadata. The package
records are not installed dependency readiness, a durable ready marker or
execution authority. Native metadata shape/IDs follow the verified PlatformIO
6.2.0 contract; see `rust-avr-package-metadata.json` for exact source and tests.

The current native workspace milestone shares the original 39 palette tokens
across three themes (117 exact color values) and Montserrat between GTK and
Win32 chrome. GTK loads original action SVGs; Win32 reproduces native brand
paths but still uses text action buttons. Its action/tool-tab icon parity stays
open. Keep toolbar, Controls, source tabs and the seven tool tabs
native; only Monaco/xterm are embedded. Unavailable application actions stay
disabled rather than reporting a simulated success. At `297cae7`, both adapters
accept `--project`, `--theme` and `--workspace-smoke`; shared `workspace_project.rs`
uses `mcu_core::ProjectService` on a worker. Exact ordered acknowledgements and
known-ID newer dirty revisions govern native controls. GTK's Project picker
opens an independent process and preserves existing buffers.
The shared `ProjectSessions` state retains that service, workspace ID and
original `DocumentSnapshot` baselines after the read worker completes. One
pending or active read belongs to each native window; another project must open
independently. Exact ordered IDs commit the pending session. Failure/timeouts
cancel pending state, while accepted state remains through themes/resize/detach.
Move the pending renderer script out before browser dispatch; never retain a
session/Evidence borrow across a call that can reenter IPC. Original read-session
baselines are not current disk identity or a live/coexistence write lease. See
`native-project-sessions.json` for that read-only checkpoint.
The subsequent Save continuation adds `host::source_save::NativeProjectSession`,
bounded known-ID UTF-8 snapshot transfer and worker-only Save/Save All on GTK and
Win32. Preserve models, undo, selection and newer dirty revisions on acknowledgement.
Save All commits files sequentially, acknowledges completed files and stops at
the first failure; it is not project-wide atomic. Recheck native identities,
exact prior bytes, effective OS write access and preservable metadata. Linux
ACL/xattr/ownership changes refuse; retain every observed unexpected original
and block further writes after a recovery conflict. Native leases do not qualify
legacy Python coexistence or hostile same-user final-use races. Keep full
recovery messages accessible when compact status labels elide them.
`--save-smoke` uses actual native Save/Save All callbacks on owned two-file
fixtures; verify disk bytes, BOM/Unicode, late edits, external conflicts and
retained history separately from read-only `--workspace-smoke`. No live
activation/registration, settings/cloud/device write or build/package service
is enabled by Save. See `native-source-save.json` for exact final checks.

The Save checkpoint at runtime source `e4f7c270` passes 29 Linux native library
units or 27 Windows library plus eight Windows binary units, with 32 Save,
19 workspace and 17 detach GUI checks on each qualified host. CI `39826385795`
covers Windows Server AMD64 and Ubuntu 24.04 AMD64/ARM64; Ubuntu 26.04 ARM64
passes in `39827591406` and AMD64 in `39874766179`. The Ubuntu 26 follow-ups
change workflow qualification only. Keep these native preview results separate
from shipping Python and Windows 10/11 desktop, physical-device and Wayland
qualification. A lost Save worker disables further writes, retains dirty buffers
and requires reopening; completed files may already be on disk.

Windows native Project picker/HICON are implemented in `0e0db8a` with passing native units/GUI.
The picker launches current Rust EXE with literal OS path/theme arguments on a
worker, cancel/no-spawn, 16-child cap and retained parent buffers. The bounded
original-ICO parser has three pure tests; main/detached own small/large HICONs.
Use DWORD-aligned `Vec<u32>` payload storage with exact bytes/length; scoped
re-review is clean after the alignment P2 fix. GTK embeds the existing app icon
in main/detached windows; all five captures verify 256×256 `_NET_WM_ICON`.

After building `mcu-native-ui-probe`, run
`.venv-linux/bin/python3 desktop/native-ui/verify-smoke.py --workspace` for the
19-check owned GTK workspace fixture, separately from the original 17-check
detach smoke without `--workspace`. The workspace fixture proves retained
models, dirty state/selection, themes, undo and unchanged source bytes; its
default receipt lives under `audit/migration/scratch/native-workspace/`. Put
continuation captures/receipts in `temp/` by supplying the developer controller
an `OutputDirectory` rooted in an owned temp folder. The historical read-only
workspace checkpoint has 23 Linux native units, GTK 36 GUI and strict
Linux/MSVC-target Clippy. Its full CI
`39539221917` at `49ab312` also passes Windows 28 native units/36 GUI and both
Windows Python editor jobs. Runtime source equals `eb9d13c`; the follow-up changes
only the workflow's expected workspace contract. Retain the five controller
lifecycle and three path checks. Historical original-size three-theme captures live in ignored
`audit/migration/captures/native-workspace/`, alongside reviewed compact 960×540
and `GDK_SCALE=2` captures (measured 1792×1062 on 1920×1080). Native reading spans
and active controls remain visible; normal close/source-byte preservation pass.
At `e334d7b`, focused CI `39392866712` passes all five jobs: 17 native Windows
Server checks and 35 GTK checks on each Ubuntu AMD64/ARM64 host, including
Win32 short-height/DPI corrections. Later logo/action-ink corrections are in
`297cae7`; both Ubuntu jobs pass and its Windows workspace failure is corrected
by the passing `0e0db8a` rerun below. Settings, menus, auxiliary
screens, tool-tab icons and live toolbar/service behavior remain exact
design-parity work.
New `297cae7` CI `39421097096` finishes 4/5: Ubuntu 35 GUI plus the extra 40-tab
regression and policy checks pass; Windows old 17, three source-state units and
policy checks pass, but the new 18 workspace fails before assertions at trusted-
root path spelling. The shared prefix fix preserves the selected literal path;
three local reader checks/GTK 35 pass, then Windows 35 passes at `0e0db8a`.
The GTK row must scroll all sources without growing the
window (GREEN window 960 / row 6412 / 40 retained tabs; 42-source capture 960×540).
The earlier pure Onehorse/MiniMain checkpoint has 126 default tests (119+7), 951 differential
decisions (16 positive / 935 empty) and 11 protocol checks. It has no trusted
installed-metadata reader, Arduino Q hook selection or real Rust build caller.
BLD-01 remains pending; bounded source/policy reviews do not retire a service.
The combined `0e0db8a` Windows-only CI `39426407678` passes its native job:
16 library/seven Windows binary units, 17/17 detach, 18/18 workspace, recipe
951 + 11 protocol checks. Real owned small/large HICON, deliberately unaligned
buffer and Unicode/space source fixtures pass. Preserve the four prior jobs at
their `297cae7` source; no new full-matrix execution is implied. Native-UI
caption checkpoint `6ef749a` differs only by “Select serial port” (strict MSVC/fmt checks), with no
popup Escape change. Actual chooser/child survival, Windows 10/11 input/IME and PE Explorer icon/
packaging need separate evidence. No new dependency/lockfile/runtime entry.
Native profile cleanup is scoped to owned audit scratch. WebKit helpers can
recreate empty owned directories after Rust exits; do not claim zero residuals
from a manual preview. The controller stops captured descendants. Keep later
working-tree changes, fractional-DPI/mixed-monitor behavior, real desktop input
and full service integration gated independently. Prior checkpoint CI never
automatically qualifies working-tree changes. The ledger stays 14 partial/53 pending and zero
Python application services retired until their actual full contracts pass.
See `desktop/native-ui/README.md` for current host-specific preview flags.

For compatibility-backend work, use `audit/migration/rust-board-compatibility.json`
and `desktop/scripts/verify-board-compatibility.py`. The development scope fixes
owned package/hook replicas; bounded native descriptor snapshots confer no build
or package-generation authority. Keep ordinary differential matches separate
from original exceptions and stricter JSON/path refusals. The `backend_only`
workflow input runs native backend checks without GUI/editor dependencies.

`FixtureRecipeAuthority` in `host/recipe_snapshot.rs` pins native ancestors and
consulted files, binds native selection/host/options, and rereads raw bytes.
See `audit/migration/rust-recipe-generation.json` and run
`desktop/scripts/verify-recipe-generation.py` for owned mutation/protocol checks.
Receipts remain opaque worker observations; stale/failed/empty results refuse.
Their per-observation limits do not freeze packages or close active ABA/final-use
races. The current Python offline wrapper imports app settings, so a later Rust
compile worker needs an explicit tool-only policy/runtime boundary before spawn.

For explicitly requested configured-index board qualification, use
`direct/BOARD_COMPILE_CAMPAIGN.md`. Keep inventories, package stores and real
sample builds isolated in owned scratch, record every unresolved/ambiguous
declaration, require exact ID/name evidence and pin platform/board manifests.
The runner is Linux-only pending Windows lifecycle qualification. Retain its
5 GiB reserve and 6 GiB owned-growth cap; partition large ESP32 families and
never delete user/global stores. Compile-only evidence does not qualify upload,
reset, application integration or physical USB hardware.
The shared `main/core/platformio_board_compat.py` applies only exact, versioned
Onehorse DIO boot/SDK and MiniMain S2 native-USB recipe repairs after reading
bounded installed metadata on compile/upload workers. Require exact board bytes,
platform dispatch and package identities; preserve explicit/new recipes and never
rewrite installed packages. Run `direct/verify_platformio_board_compat.py` in
isolated fixtures. Its cold campaign retry is build-only and retains both
attempts; never extend that policy to upload/reset or hardware writes.
For experimental Linux Arduino Q rc.4, the verified tool-only post-script
`src/modules/arduinoq_link_paths.py` preserves linker paths with spaces as SCons
file nodes. Require exact platform/board/builder hashes and framework identity;
keep its digest in generated INI inputs to invalidate firmware reuse on changes.
It is an approved firmware-tool hook, not a Python application service. Port its
selection/ownership policy to Rust with the remaining backend; Python may remain
inside the external builder. Never patch installed package files.

The parallel prototype lives in `desktop/`; the Python application remains the
behavior reference and release entry point. Read `audit/migration/STATUS.md`,
`audit/migration/parity.md` and `audit/migration/HANDOFF.md` before continuing.
Preserve existing Monaco/xterm,
fonts, icons, templates, target definitions and tool-runtime hooks. Full feature
parity is required on Windows 10/11 AMD64 and Ubuntu 24.04+ AMD64/ARM64 before
replacement. CI build/fixture results do not qualify desktop hardware support.

Keep prototype filesystem writes inside its explicit `audit/migration/scratch/`
sandbox; do not enable live workspace/settings/cloud/device operations until the
ownership, filesystem-race, coexistence and native qualification gates pass.
Core service ownership comes from the native window, never a renderer-supplied
owner. The current whole-webview transfer probe is feasibility evidence only;
editor-only detach, native keyboard/IME/focus and mixed-monitor behavior remain
separate gates. Preserve fixed Firebase deployment and OS-vault account policy;
embedded client configuration encryption does not replace server authorization.

Use `bash desktop/scripts/verify-local.sh` on Ubuntu or
`powershell -File desktop/scripts/verify-local.ps1` on Windows with the pinned
toolchains and native prerequisites. Reference Python needs `psutil>=5.9,<8`
for the native process and registration proofs. The fixtures compare serial
decoding, settings merges, scaffold bytes, resource/transport decisions and
ownership policy with the original Python functions without opening live
settings, caches or hardware. Keep Rust Clippy warnings and Python warnings as
errors. Reuse the owned Cargo target
directory so probes cannot run stale binaries from an inherited target override.

Migration audit material belongs in `audit/`, overriding the older `temp/audit/`
convention for this work. Commit compact reports and handoffs; keep large logs,
captures and scratch projects in its ignored subdirectories. Update audit and
skills at the end of actual code/check work unless an earlier update is needed.

The current Python release ZIP intentionally omits the top-level `desktop/` and
`audit/` developer trees. `direct/build_release.py` records their file/byte counts
while continuing to reject accidental personal state and protected cache paths
in shipped sources. Run `direct/verify_release_sources.py` for source selection;
the full packager verifies all file hashes, installer receipts, bundled Windows
runtime and native launcher architecture/permissions without launching installers.

The prototype also verifies BOM/mixed-newline source handling, fixed-child PTY
renderer-to-host consumed-byte acknowledgements, four pure transport helpers,
and isolated Rust/Python OS-lock interoperability. Pure ownership plans and
locked registration fixtures now preserve legacy claims and concurrent updates.
Gather native process/path evidence inside the same locked transaction on a
worker. Only native `Exited` evidence frees a claim; all `Unknown` reasons,
including `ZombieOrDead`, reserve it. Never equate that reason with the core's
confirmed `NotRunning` evidence. These proofs do not enable live workspaces:
the legacy PID-keyed schema represents one workspace per process, and
checkout-local package event roots can point at one user-wide store. Resolve
live activation/release, source-save leases, shared event roots and native file
identity before promoting writes. Preserve original bytes for unchanged/undone
source models; retain BOM during edits and disclose edited mixed-line-ending
normalization.

Native identity fixtures use metadata-only retained root/source handles and
decimal strings for 64-bit identity fields. Keep `FILE_ID_INFO` failures explicit;
never infer identity from paths, timestamps, truncated indexes or file size.
Share Windows device-stem refusal (including COM/LPT superscript ¹²³ and spaces
before extensions) across core sources and native metadata paths. Exercise
junction roots/ancestors on Windows and symlink/FIFO refusal on Linux. Identity
equality survives in-place content edits and is not a content digest or source
write lease. Keep final replacement races, metadata preservation and durable
recovery gated independently. The fixture controller bounds process/pipe
cleanup; the native input deadline alone cannot bound a blocked output consumer.

The pure Rust Send queue retains active-plus-pending accounting and captured
native generation/connection/port/baud state. A future native worker performs
only one finite-timeout write per begun request; never flush, retry a remainder
or accept renderer-supplied connection evidence. Apply failure effects only to
the captured connection; stale failures cannot disconnect its replacement.
Recheck compile/busy/open state before the attempt and before successful echo.
Compare deterministic stepped traces with the original Python class and count
typed protocol refusals separately. The pure queue does not qualify a driver,
serial UI, unplug handling or actual hardware delivery.

Native first-run/ESP32 fixture checks support both the older
`toolchain-xtensa-esp32` and Espressif32 8's unified `toolchain-xtensa-esp-elf`
layout through `direct/native_esp32_fixture.py`. Require declared toolchain
metadata, matching installed package identity, contained paths and native ELF64
CPU before the real Compile-button probe. A missing legacy filename is not proof
of a foreign compiler. Check all installed declared known generations, so a
native old package cannot mask a foreign new one. Unknown layouts fail closed;
these checks neither install packages nor replace real firmware compilation.
Run `direct/verify_native_esp32_fixture.py` with the private runtime and retain
fresh Ubuntu AMD64/ARM64 setup/compile evidence separately from USB qualification.

`src/assets/xterm/` is VS Code 1.149.0's terminal engine, byte-identical to the
integrity-checked npm `@xterm/xterm@6.1.0-beta.337`, `@xterm/addon-fit@0.12.0-beta.333`,
`@xterm/addon-webgl@0.20.0-beta.330` and `@xterm/addon-unicode11@0.10.0-beta.331`
(`audit/migration/xterm-provenance.json`); retain their licenses in
`desktop/ui/notices/`. Keep the file names: the desktop prototype embeds them. The
original 22 resource sources still produce 25 identical copies; four notices bring
staged output to 29 files. Run the offline asset-provenance verifier after staging. These matches
do not close Monaco/transitive-bundle notices, codicon attribution or the full
dependency/installer provenance gates; do not substitute current upstream text
for an unidentified artifact's notice.

Preserve untouched native metadata as validated opaque JSON fragments; do not
round large Python integers or reinterpret private-marker-shaped objects through
`Value`. The registry uses private `IgnoredAny` boundaries and manual composition
without requiring a direct `raw_value` feature declaration; known creation
timestamps use `float_roundtrip`. Tauri transitively enables
serde_json `raw_value`, so removing a direct feature declaration is insufficient.
Keep caller-field validation, unknown-peer retention and reused-PID clearing.

When hiding the legacy AI bar, move focus to Monaco or a visible toggle before
setting `aria-hidden`; blur only if focus still remains inside the hidden bar.
Native editor fixtures must size the child viewport, wait for bounded layout and
preserve models/dirty buffers/focus. Record the actual OpenGL and Vulkan renderers:
Mesa llvmpipe functional results do not qualify hardware GPU performance or
prove that no GPU backend initialized. Keep native 100%/200% evidence separate
from Tauri input and Windows/Pi desktop qualification.
The editor-review capture guard accepts only resolved checkout `temp/` or
`audit/migration/captures/` descendants; preserve root and nested-symlink escape
refusals when adding CI capture paths.

## Linux Mint and Fedora (no macOS)

The admission policy is `src/modules/ubuntu_release.py`, mirrored in shell builtins by
`direct/ubuntu/release_guard.sh`. Change both together. Each distribution is explicit:
Ubuntu 24.04+, Mint 22.x whose `UBUNTU_CODENAME` is `noble` and Fedora 44+. `ID_LIKE` never
admits a host. macOS support was dropped: `require_supported_ubuntu` and
`get_platform_backend` refuse `darwin`, and there is no macOS launcher, adapter or runtime.
Mint behaves as its Ubuntu base; LMDE has no such base and stays refused. Adding a release
means its own verified package tables and CI row, not a looser check.

- Fedora's package names live in `direct/ubuntu/fedora_packages.py`, one per SONAME or tool,
  because many do not follow from the library name. Confirm changes against Fedora's
  repository metadata. `system_setup.py` runs `dnf` or `apt-get` from the same allowlisted
  flow; Atomic desktops get `rpm-ostree` guidance rather than a failing `dnf`.
- `elf_matches_host` accepts only ELF64 for this CPU; `MACH_O_MAGICS` stays only so a copied
  Mach-O binary is recognized as an executable that is not native.
- Verify with `direct/verify_ubuntu_release.py` and `direct/verify_linux_distributions.py`. The cold first launch on real userlands needs a
  real machine now that CI is gone. A container has no physical desktop or USB, so that remains separately open.

## Library and Board Browser

The application contains no Tk. `main/qt/package_browser.py` is a PySide6 window over
`arduino_lib_req.BrowserEngine`, which owns every catalog, download, checksum and
archive behavior and imports no toolkit. The window paints before any catalog is read.

- Lists are `QAbstractListModel` plus `QListView` with uniform item sizes, so thousands
  of rows cost only what is on screen. Never add per-row widgets or "load more" batches.
- Workers report through `QtTasks`, one queued boundary with coalescing keys and no idle
  timer. `browser_loading.LatestScan` keeps one active scan plus one latest request.
  Workers never touch a widget; stale results are discarded by revision.
- Close hides the window with its loaded state; only workspace shutdown ends the process.
  `ubuntu_download_manager` stays toolkit-free, and the window watches its channel with
  `QSocketNotifier`. Windows keeps its `.dm_hwnd` and trigger files, polled by `QTimer`.
- Text contrast stays at least 4.5:1 in all three palettes, including selected rows and
  disabled inks. Selected-row icons are rendered for that row's background.
- Verify with `direct/verify_package_browser.py`, `direct/verify_browser_loading.py` and
  the isolated `direct/qt_browser_fixture.py`, offscreen. No fixture may start downloads,
  Bootstrap installers, accounts or live metadata workers.

First-run setup opens PySide6 from the private runtime. If those packages are missing
or damaged, Windows never opens a console: `bootstrap_console.py` is a windowless holding
view while setup restores only PySide6, then the display moves to Qt before the installers
and other packages. If this process already loaded Qt, Bootstrap restarts once with
`--resume-setup-window` so pip can replace the files; a second failure is a MessageBox.

`install_no_focus_lines` in `main/qt/theme.py` removes focus from buttons, tabs, sliders
and non-editable dropdowns in one style polish per widget, and the stylesheet's universal
`outline: none` removes the remaining rectangles. Text fields, lists, the editor and
terminals keep keyboard focus. Every Qt application entry point must install it.

## SVG action contract

Developer Access field captions/controls are top-aligned inside grid cells.
Category feedback spans the classification group below its controls. Unbounded
wrapped feedback gets a complete reading minimum at its actual native width;
bounded ticket text keeps a one-line minimum with its own scrollbar. Queue
measurement and geometry refresh after font/style/width dispatch, retaining
literal text, selections, drafts and focus. Verify message show/hide, success,
warning and long errors in create/edit, login and connection forms. The native
`direct/verify_ui_layout.py` matrix renders workspace/tool panes, Resources,
setup and auxiliary dialogs at five display scales in separate processes;
continue collecting evidence for later screens after an individual failure.
Windows Qt ranges and native Ubuntu 24.04/26.04 were covered by the removed ui-layout
workflow and now need those hosts.
The host's private `env` / `.venv-linux` must exist for workspace rendering;
never weaken private-Python enforcement to accommodate a fixture. Native
top-level windows can clamp requested sizes or apply an older splitter minimum
before delivering resize. Validate actual reading/view bounds, retry a bounded
resize after reflow, and reveal complete actions through nested scroll areas on
short monitors. WebEngine CSS dimensions follow its actual contents rectangle
and zoom. Keep geometry/reading/focus assertions intact.

Use the local `src/assets/icons/actions/*.svg` family for application-owned marks.
Keep geometry original: chamfered silhouettes, routed strokes and open terminals.
Keep text and SVG state separate; no decorative emoji or icon-font glyphs in
controls, generated app messages or editor chrome. Retain accessible action names
when compact buttons hide text. Render normal/active/disabled inks from the actual
widget palette, including colored action fills; Developer Access retains its
paper inks.
Preserve list selection/scroll callbacks and explicit CLI board choices.
Compatibility warnings use `SOFT_WARNING_PREFIX` and the shared classifier,
including older stored cautions; never infer severity from an empty prefix.
Log status marks paint beside literal text and never enter copied journals.
Use `SvgLogGutter(..., transparent=True)` for transparent setup journals; never
fill them from an inherited Base palette. Retain the opaque default for normal
Build Console logs. Check the composited gutter against its underlying glass in
both setup views and all themes with `direct/verify_bootstrap_headers.py`.
Read setup status ink from the first visible text fragment, never the paragraph
separator's inherited format. Blank blocks carry no mark. Position marks from
each block's first QTextLine geometry, including mixed heading/result fonts,
wrapping, scrolling, restored journals and failed-stage recoloring. Check every
visible marked row against the native cursor rectangle at all five scales.
Preserve user Unicode in sketches and serial/terminal input/output.
Verify `direct/verify_svg_icons.py` and `--native-tk`, plus theme, panel, build,
setup, downloader and editor fixtures. Windows Qt ranges and native Ubuntu at
100/125/150/175/200% scale need those hosts (no CI); Linux mocks are not Windows execution.

## Search, review and preparation modes

- Use `main/core/upload_log.py` for every upload backend on both hosts. Preserve
  boxed Upload Target/Summary, keyed AVR write/verify progress and recognized
  BOSSA/DFU/OpenOCD stages; diagnostics and unknown records must remain visible.
  Format after raw erase/write detection, never use presentation for replay,
  cancellation or hardware control. Resolve baud with `serial_upload_speed`:
  exact board defaults for AVR, selected capped ESP baud, no invented baud for
  USB/programmers or Arduino CLI recipes. Controls, headers, summaries and saved
  hardware state must agree; monitor baud stays independent. Only report verified
  data when the programmer reports verification. Verify representative output,
  real mocked Windows AVR dispatch, native-host contracts and all three console
  palettes using `direct/verify_upload_logging.py --render`, upload workers,
  Ubuntu logging and Arduino backend fixtures. Keep host resources separate.
  The MicroPython firmware write goes through the same `UploadLog`:
  `MicroPythonBuildLog.esptool()` names bootloader, partition table and
  `micropython.bin` with `use_images`, so esptool's "Writing at" lines become
  the app's Flashing [n/3] bars; `esptool_done()` ends it in a `finally`.
  `MicroPythonBuildLog.connecting()` gives each REPL/WebREPL attempt its own
  `micropython-connection-<n>` key, and the uploader's "Connected to … on <port>."
  replaces that row with the Connected line.
  `_prepare_project_packages` runs ensurepip and pip with `--quiet` (`_pip_command(..., quiet=True)`)
  and prints one "Installed …" line; `micropython_log._PIP_PATH_LINE` also drops pip lines that
  only name a folder on the PC (Looking in links, Processing <path>, Requirement already satisfied).

- Ctrl+Shift+F opens the owned modeless Find All dialog. Search only root editable
  sketch sources/text notes, overlay dirty Monaco snapshots, use literal case/word
  options and UTF-16 locations. Keep one background worker, discard stale queries,
  and bound bytes/files/results. Preserve the active buffer on result navigation.
  Catch snapshot-provider failures and release running state; same-query reopen
  and explicit Search must request a fresh generation. Keep renderer snapshots
  across queries until a newer bridge edit/save invalidates them. Report stalled
  storage with a single owned watchdog, cancel cooperatively and retain the one
  worker until its read returns. Previous/Next, F3/Shift+F3 and query Enter wrap
  through matches with a position counter; keep the modeless dialog and its
  keyboard focus available. Measure automatic table columns from visible rows
  to keep large result sets responsive. Verify automatic/no-match searches,
  failures/retries/reopen, four-result cycling, stale queries, real Monaco range
  navigation and compact/wide palettes in `direct/verify_project_search.py`.
- Keep C++ brace Enter rules in the lazy language configuration and respect each
  model's tab/space settings. Empty projects/new sketches use empty setup/loop;
  the tab bar's new .cpp/.c are empty, headers only `#pragma once`. New Project's
  checked .h also adds its exact quoted include to the generated .ino and
  optional .cpp through `main/core/project_scaffold.py`. Without .h, its .cpp
  remains empty. Keep backend and standalone selector templates identical,
  preserve explicit Blink, and never overwrite an existing sketch folder.
- Files are added with the source tabs' + chip (`NewFileDialog`, which always asks
  for an extension and opens the file through the `activate` add event) and renamed
  or deleted from a tab's context menu; the Actions row has no Modify button.
  Delete moves the file into the project's hidden `bak` folder through
  `main/core/project_bak.py` (numbered `name (1).ext` copies, never adopting a
  file or link named `bak`); `get_sketch_files_fast` skips `bak`, so it gets no tab
  and is never a build input. QMenu.exec cannot be patched on the class, so
  fixtures choose through `_exec_file_menu`.
- Wrap tab-bar Add/Rename/Delete in `AIEditWatcher.user_file_operation` before
  mutation. Invalidate in-flight scans, baseline success/failure and deleted paths,
  and refuse changes to a file with a pending review. Never classify these manual
  actions as AI. Watch root .txt notes and source files, excluding symlinks.
  Emit the dedicated project-file event rather than the project-switch event.
  Use `src/editor/project_files.js` to reconcile affected tabs through the
  bundle's narrow file-store hook while retaining unrelated models, undo stacks, dirty
  buffers and tab order; keep terminals, assistant, logs and hardware selection.
  Refuse Rename/Delete of an unsaved affected buffer. Queue current AI source
  metadata through the existing serialized writer, and reject stale renderer or
  project generations. Successful local/cloud selection closes and disposes the
  selector; stop its pending preview/foreground work without disturbing the chosen
  workspace. Verify rapid file operations, project/renderer changes and full-load
  overlap with `direct/verify_project_file_lifecycle.py` in isolated fixtures.
- AI Changes uses timestamped per-file cards grouped by known submitted input.
  Observe PTY input passively; capability replies/Unicode/paste must still pass
  unchanged. Unknown external prompts use labeled activity groups, never invented
  titles. Keep before/after previews, per-file Accept/Reject with navigation and
  counters, history bounds (200 cards / 4 MiB), truncated-preview notices and
  atomic replicas. Delete history never removes pending reviews or recovery copies.
- AI Changes Before/AI edit previews use `CodePreview` with independently numbered
  source blocks. List child rows show the filename above the local timestamp
  and keep Decision alongside, reserving readable list width/height and full-path
  tooltips. Prompt groups and review navigation retain their original IDs.
  Do not paint numbers inside copied text. Align preview gutters to real
  QTextBlock geometry under scrolling/wrapping and update widths for fonts/digits.
  Preserve unchanged preview text/scroll/selection through themes. Terminal
  contexts carry `source: "cli"`; built-in OpenCode uses `source: "assistant"`
  on Windows and Ubuntu, with `sourceVersion: 1` on both. Carry `promptSource`,
  `promptSourceVersion`, accumulated `promptSources` and original prompt through
  pending snapshots, journals, navigation and decision/Undo/Redo summaries.
  Display CLI or Assistant in AI Changes and review/history; combined pending
  sources show Mixed, including combined AI Changes cards. Retain the observed
  prompt text during merges (bounded to 2000 characters); never replace it with
  a generic mixed-source title. Old unversioned entries and unobserved sources stay Unknown:
  earlier producers tagged both channels CLI, so neither their tag nor fallback
  title proves a source. Preserve old journals without migration. Freeze context
  at first observed change through settling; merge sources when content changes
  again and ignore pre-watcher-session prompts. Reset passive trackers on PTY
  generations while preserving bytes, Unicode, paste and backpressure. Source
  association is observed prompt context, not process-level file-write tracing.
  Verify `direct/verify_prompt_sources.py`, `direct/verify_ai_changes.py` and the
  offline review renderer with mocked PTYs and isolated journals under temp/.
- `navigateToSource` activates the exact tab/model, converts codepoint columns to
  Monaco UTF-16 and can reveal a line at the top even for wrapped/final lines; Find All
  and review navigation use it. Preserve dirty models and tab order. Verify with the
  real offline renderer fixture `direct/verify_editor_review_ui.py`, which also fails on
  asynchronous JavaScript console warnings/errors.
- `.c` Monaco models use their own C tokenizer, keyword-version suggestions,
  standard headers, snippets and brace rules. Keep `.ino/.cpp/.h/.hpp` as C++.
  Ensure the first lazy C load cannot replace C rules with the shared C++ grammar;
  register completions once, preserve model identity/dirty buffers and reuse
  cached token metadata. Verify cold/normal offline renderer startup with
  `direct/verify_editor_c.py` and the editor resource verifier.
- AI Review/History Hide and the source-tab toggle only change bar visibility.
  Keep the bar on one nonwrapping row; progressively elide filenames/messages
  and compact navigation/metadata for narrow or short editor viewports, retaining
  tooltips, accessible action names and every decision/history control. Verify
  real review/history actions and long labels at 100–200% renderer zoom.
  Retain pending decisions, history actions, decorations, signs and read-only
  state, remembering history visibility in sessionStorage across renderer reloads.
  A newly pending AI edit must reopen its Accept/Reject review bar so a decision
  never depends on finding a hidden toggle.
  Use static workspace theme tokens for the bar and diff ruler/gutter colors.
  Split replacements into shared modified lines and excess added/removed lines;
  removals anchor with red gutter/boundary without tinting surviving text, while
  whole-file deletion retains red before-content. Theme changes must recolor the
  current Monaco decoration ranges rather than replaying their original ranges.
  Verify `direct/verify_ai_line_diff.py` and `direct/verify_editor_review_ui.py`
  with synthetic models and mocked bridges; captures belong in `temp/`.
- Coalesce QWebEngine show, resize, splitter and detach/attach geometry bursts to
  one Monaco layout per rendered frame. Do not observe Monaco's own canvas anchor
  or call `QWebEngineView.update()` merely to resize: both can cascade canvas
  repaints and expose a black frame. Preserve existing Monaco models, dirty tabs
  and focus. Verify the scheduling fixture with `node direct/verify_editor_layout_scheduling.js`.
  Keep the flex viewport pinned to its host and supply its current CSS dimensions
  to Monaco. A DPR change must schedule layout even when CSS dimensions stay
  unchanged; never multiply CSS dimensions by DPR. Embedded Windows terminal and
  assistant children use native GetClientRect bounds for SetWindowPos, with
  coalesced synchronization after Qt resize/show/screen/DPR events. Preserve
  sessions and verify scales below 100% as well as fractional/high scales.
  Current Ubuntu Qt 6.12/Chromium probes reproduce underpaint at forced
  `QT_SCALE_FACTOR=0.75` even with correct CSS bounds, on offscreen and xcb.
  Do not claim sub-100% paint support from DOM assertions or multiply DPI to
  conceal that compositor limitation. Keep native painted evidence separate
  from logical geometry and synthetic window-manager fixture constraints.
- Offline mode defaults off. Windows and Ubuntu startup require the local runtime
  and the quick board stage's marker, or with Offline Mode on the certified complete
  plan. SCons-only installations enter Bootstrap automatically; Windows --repair
  passes `--auto` like every setup and reuses valid packages. Additional exact targets use
  explicit board preparation. Both modes retain the bootstrap-only installer
  boundary. Offline Mode controls board/library preparation only and never
  blocks application networking. Settings confirms disk/restart or removal of owned
  extras, rechecks busy/other-window state, saves acknowledged buffers, then a
  private helper waits for exit before native Bootstrap --repair. Report failure
  and roll back mode without dropping buffers. Cleanup authenticates per-host
  extras and rejects links/unknown content; preserve shared toolchains and sketches.
- Developer Access checks Firebase connectivity independently of Settings Offline
  Mode. Never infer its connection state from package-mode flags or inherited
  environment markers. Display a simple endpoint status and Retry action.
  Distinguish configured, Firebase signed-in and local access; endpoint tests
  prove reachability only. Test the configured Firebase HTTPS endpoint directly;
  a generic internet probe must not veto authentication or ticket synchronization.
  The compact Developer Access form shows a readable connection reason and
  Retry action; its settings only manage the local access key. Run initialization, credential/config reads,
  account authentication, endpoint diagnostics and ticket CRUD off Qt through
  serialized background tasks and queued slots; filters use the retained ticket
  snapshot. Preserve literal passwords, validate returned token and UID, redact
  request URLs/tokens from errors and clear an earlier session on a failed attempt.
  Deny HTTP redirects before authenticated requests can forward tokens; validate
  Firebase HTTPS destinations immediately before opening each request.
  Bound authentication replies to 64 KiB, ticket replies to 4 MiB and errors to
  8 KiB; close HTTP error responses after extracting safe provider codes.
  Keep the five-click toolbar entry as the portal's Easter egg. The production
  gesture counts completed releases once, including native double-click sequences,
  and opens after exactly five clicks and a brief pause. Import Qt geometry types
  such as QRectF from QtCore. The UI verifier must construct the real portal through
  the trigger as well as test ordinary/double clicks and failed launches.
  Failed launches offer Retry and details; offer Repair and restart only for known
  missing runtime modules or Qt library loader errors. Source import errors require
  source fixes, never installer loops. Reuse the save-acknowledged Bootstrap restart
  handoff; check busy/other-window state before and after save, retain the project,
  clear inherited runtime markers, and preserve package mode during runtime repair.
  On native Windows, run the portal/service/restart verifiers with QT_QPA_PLATFORM=windows
  across both supported Qt binding ranges and fresh 100/125/150/175/200% processes.
  Inspect actual combo/menu/recovery popup styling and action bounds as well as
  the dashboard and forms. Mocked Windows dispatch from Linux is
  not native Windows execution evidence.
  Every Developer Access screen uses neobrutalism independently of the workspace
  theme: solid cream backdrops, NeoCard paper fills, 3px black outlines and hard
  offset shadows. Apply it to dashboard, stats, tickets, create/edit forms,
  connection/local-key settings, menus and recovery prompts as well as login.
  Do not use GlassCard/GlassWorkspace, reflections, gradients or compositor effects
  inside this portal. Keep semantic text inks readable on the solid accent fills.
  The production sign-in uses one responsive card with the real Firebase/local-key
  controls; do not copy the prototype's illustration or sample credentials.
  Keep original SVG chip/circuit artwork inside the sign-in card. Use the shared
  SVG icon family for inputs, mask toggle and recovery actions; paint artwork in
  Qt logical coordinates without polling/animation or applying monitor DPI twice.
  Category creation remains in the ticket forms: validate and save names in the
  per-user portal config off the GUI thread, preserve ticket-snapshot categories,
  and filter the cached ticket snapshot by status and category. The shared Qt
  source supplies the same portal layout on Windows and Ubuntu.
  Local access uses a user-configured salted PBKDF2 key (at least 12 characters),
  never a universal default key or cloud identity. Changing an existing local key
  requires an authenticated session. Keep cloud fallback caches partitioned by
  verified UID and provider identity outside the checkout; never fall back to
  another account's or legacy local cache. Save cache updates atomically. Verify service
  behavior with `direct/verify_owner_ticket_service.py` using mocked vault,
  configuration, probes and HTTP, together with the offline-mode verifier.
  Keep dashboard cards constrained to the viewport; ticket titles, descriptions
  and metadata must wrap even for long unbroken words, URLs and code/log lines.
  Preserve literal text and selection rather than inserting break characters.
  Keep search, filters and ticket actions visible at compact/scaled widths,
  using bounded vertically scrollable reading areas for long notes so a log
  cannot create an enormous cached card surface. Retain the complete text for
  selection/copying. Verify long-text ticket fixtures in all three palettes
  without creating real tickets.
- A Cloud sketch carries `src/` (`.ino .c .cc .cpp .cxx .h .hh .hpp .hxx .s .txt`,
  any depth) and every non-hidden file of `data/` besides its root files. The
  published rules and the APK allow only flat `name.(ino|cpp|c|h|hpp|py|txt)` names,
  so folder files are stored flat as `src~h~Name.h.txt` / `data~index.html.txt`
  (`~` separates path parts; `%`→`%25`, `~`→`%7E` inside a part) and non-UTF-8 bytes
  as Base64 under `data.b64~…`/`src.b64~…`. `_root_snapshot` builds these, Pull maps
  them back with `_sketch_path`, and a root file named like `src~…` is refused. No
  symlinks; limits stay 128 files, 1 MiB each, 4 MiB total. The APK lists such entries
  as `.txt` files until it learns the mapping. Verify `SketchFolderChecks`.
- Cloud sketches use `main/core/cloud_sketch_service.py` and the selector's
  `CloudSketchPanel`. All provider/keyring/Auth/RTDB/source operations run through
  a bounded serialized worker. Cloud connectivity is independent of package
  Offline Mode: the Cloud tab probes its Firebase endpoint with an unauthenticated
  HEAD request that reads no database body.
  That status informs the user but never gates sign-in. Offline Mode applies only
  to board/library preparation; application networking remains available. Validate
  every Firebase HTTPS destination against the built-in application provider.
  Pin the public client configuration to the `mcu-flasher-c46e3` deployment;
  never expose provider editing in Cloud or Developer Access, or honor legacy
  provider settings from files, environment variables or the OS vault. Public
  Firebase identifiers are not credentials; bundled encryption cannot make them
  secret or tamper-proof. Enforce authorization through deployed UID rules and
  administrative API restrictions. Save account credentials only in per-user
  Windows Credential Manager or Ubuntu Secret Service (`secret-tool`). Never add
  a repo credential vault, plaintext fallback, password/token argv or Admin SDK credential. Save login and Remember
  me are separate options. Keep sign-in and account creation as separate views
  inside the selector's Cloud tab, and hide/gate sketch management until Firebase
  confirms authentication. Store no account credentials in the checkout. An
  empty, permission-restricted marker outside the installation only records that
  this provider has used the OS vault, so a later missing keyring fails closed;
  clear it once no saved login or session remains. A vault that cannot write after
  Firebase accepts the password (Save login or Remember me ticked, keyring locked
  or `secret-tool store` timing out, as on a Mint autologin session) keeps that
  sign-in for the session only: nothing stored, `remember_me` false, and
  `KEYRING_SAVE_WARNING` returned as `storage_warning` for the panel's status.
  Serial access on Linux: `direct/ubuntu/setup.py` calls
  `system_setup.ensure_serial_access` after the system packages. It runs
  `usermod -aG dialout|uucp $USER` through sudo (tty) or pkexec (desktop) once,
  recorded by `~/.local/state/mcu-flasher/serial-group-offered`, never fails
  setup, and otherwise prints the manual command; the change applies after the
  user signs out and back in. `micropython_backend` appends
  `serial_access_hint(port)` (port group from `os.stat`) when an upload fails with
  Errno 13 / permission denied. In-app offer for installs that never ran that
  setup step: `platform_runtime.serial_access_group(port)` (group owning an
  unopenable /dev node that the account is not listed in) and
  `serial_access_command(group)` (pkexec usermod, desktop only).
  `MCUWebBackendAPI._offer_serial_access(port)` emits `serial_access:needed`
  (`signals.serial_access_needed`) once per session from `select_port`, a denied
  monitor recovery and a denied MicroPython upload; `MainWindow` asks, runs the
  command in a `QProcess`, then offers to reopen. `serial_access_hint` says to
  close MCU Flasher and open it again when /etc/group already lists the account.
  Verify with `verify_linux_distributions.py` `SerialAccess`. Editor zoom: only Ctrl + / Ctrl - (and the menu) change the
  Monaco font. `MonacoEditorPanel.eventFilter` swallows Ctrl/Meta+wheel and
  `QEvent.NativeGesture`, `handleWheelZoom` in `src/editor/index.html` only
  blocks Ctrl+wheel, and `configure_webengine_environment` always adds
  `--disable-pinch` so a touchpad pinch never scales the page chrome. Never add
  `--no-sandbox`. Verify with `verify_embedded_viewports.py` `EditorZoomInput`
  and `verify_runtime.py`.
  A failed vault delete before sign-in still refuses. `_apply_state` only fills
  the login form from a non-empty saved login, so a failed sign-in keeps the typed
  email, password and options. `add_password_toggle` puts the eye action in every
  Cloud password field (login, create account, change password); a successful
  sign-in hides the field again. Local developer access requires a salted PBKDF2 key;
  changing an existing key requires authentication. Partition remote ticket caches
  by provider and verified UID; local access cannot inherit cloud identity/cache.
- Upload preserves the original local project. Provide explicit
  selected-sketch Rename/Delete actions. Confirm cloud deletion while preserving
  local sources/links/recovery. Compare names without case or outer whitespace;
  an existing upload name requires Replace, numbered Save a copy, or Cancel.
  Revalidate names/revisions in the worker after the prompt; Replace/Rename
  append bounded revisions and Delete uses conditional ETag removal. Rename
  retains a source-identical version for the existing published rules, so local
  working copies retain their base revision until explicit Pull. Keep these
  prompts scrollable with pinned actions and sketch actions inside the heading.
  Cloud copies always use explicit
  independent windows, a vector cloud indicator and [Cloud] title. Focus an open
  working copy without pulling; opening a closed existing copy preserves its
  saved sources. Use readable sketch folders under the configured generated source
  root's `Cloud/`, beside `Boards/` and `Libs/`; credentials and account state stay
  outside that folder. Preserve legacy working edits when adopting this location.
  Resolve open linked copies in earlier locations through a worker-owned window
  lookup before adoption; focus the existing workspace and defer copying until
  it is closed, preserving its dirty models and pending AI edits.
  Never silently number local folder collisions: ask Replace/Cancel for an
  unlinked project or a different sketch from the same account. Replace uses
  the reviewed folder/source/link digest and remote revision, rechecks them
  before publication, backs up saved sources and removes obsolete root sources
  only. Refuse foreign account/provider copies and open target workspaces.
  Same-sketch links reuse the existing folder and saved edits; Pull latest
  remains an explicit confirmed update. Handle Windows case-only source renames
  without deleting the newly restored file; native Ubuntu must remove the obsolete
  case spelling in root sources and generated staging. Recheck the cloud revision
  and open target after staging, then folder/link identity and actual saved bytes
  immediately before publication. Revalidate each affected source before replacing
  or removing it. Rollback may restore only the attempt's unchanged published files
  or still-absent deleted paths; retain concurrent external source/link edits and
  report recovery/reload requirements. Clean partial staging writes on failure,
  and refuse rollback/cleanup through a replaced or redirected root.
  Verify cancellation, collision
  replacement, races, rollback, account isolation and compact prompt actions.
  Run native Cloud UI scales serially when testing window-level mouse focus.
  Synthetic bare-panel/client-width and fake-monitor fixtures must avoid native
  window-manager automatic maximization/relocation; keep decorated dialog/frame
  checks separate. At fractional Linux scales allow only one logical pixel of
  geometry rounding, retaining full reading, control visibility and frame bounds.
  Keep the signed-in screen compact: account menu, sketch list, and relevant
  actions; open upload entry explicitly rather than showing raw paths by default.
  Pin the sketch heading and Refresh action above the list; assign spare height
  to the list rather than stretching its header. Check the real project selector
  Cloud tab as well as the standalone dialog with long names and compact sizes.
  Keep the Cloud host/scroll viewport/content transparent over the owner's glass;
  keep card/field/list reading surfaces on glass tokens and sync the standalone backdrop
  palette with the panel when themes change. Refit fixed card widths when the
  viewport alone resizes; coalesce work with an owned timer that stops on disposal.
  Push/Pull are explicit, with ETag/revision conflict handling,
  account/provider link validation, root UTF-8 source boundaries and bounded
  history. Pull confirms replacement, retains external recovery copies, validates
  snapshots and concurrent source changes, and never touches build caches/journals.
  Guard user source mutations through the AI watcher rather than recording a Pull
  as an AI edit. Cloud source operations count as backend busy and block file saves
  and hardware operations; refresh every Monaco model only after confirmed Pull.
  Verify `direct/verify_cloud_sketch_service.py`, `verify_cloud_configuration.py`,
  `verify_cloud_sketch_ui.py` and the real Monaco cloud-pull runtime fixture.
  On native Ubuntu also run `direct/verify_ubuntu_cloud_workflow.py` with
  `.venv-linux/bin/python`. Compare exact root bytes/names, real source staging,
  generated INI, exact board/framework and configured library version before/after
  a mocked cloud round trip. Its host GCC dependency probe is native filesystem
  coverage, not ESP32 compilation; do not claim native ESP32 coverage without a
  separately provisioned native fixture. Never port Windows junctions/MAX_PATH
  handling to Linux based on a Windows log. Cloud snapshots exclude packages,
  libraries and caches; preserve firmware and native host build handling unless
  a native defect is reproduced.
  Cloud reload success requires a successful strict source scan off the GUI
  thread, complete expected-file/model coverage and the
  renderer that received the request; failed loads or stale-page replies retain
  the Pull Retry state, editor lock and suspended autosave. Connection/upload
  prompts keep their form containers mouse-enabled, scroll short bodies, pin
  actions and follow monitor changes through the shared screen watcher. Verify
  window-level mouse delivery, full frame fit and readable input lines in all
  three palettes. Force a scrolling case from measured body height and native
  frame clearance; a fixed short work area can fit without scrolling on the
  offscreen backend. Keep fixed monitor cases and all visibility assertions.
  Runtime recovery checks retain both active and inactive dirty
  Unicode models through three detach/reattach and renderer reload cycles before
  confirmed Pull; never weaken the text/snapshot assertions.
  Distinguish an inaccessible/missing source directory from a successful empty
  source list; verify `direct/verify_cloud_editor_manifest.py` before accepting
  Pull completion.
  Rules and provider deployment are administrative actions separate from app login;
  preserve existing user tickets. See `direct/cloud/README.md` and validated rules.
  Capture Developer Access/settings/dashboard in all palettes and compact sizes
  with `direct/verify_owner_tickets.py --render-dir temp/audit/developer-portal`.
- An additional healthy same-installation window skips Bootstrap's
  checks while retaining runtime/mode/crash validation and immediate-child
  failure checks. Keep session/crash records and spawn logs per process; mark clean
  only after the event loop exits. Preserve live siblings through repair and
  record native/worker failures without replaying compilation or hardware writes.
- Reserve a fresh operation session before every Compile/Upload/Reset/Clean.
  Track its worker through teardown; refuse a new action while that worker lives.
  Deferred Stop captures its session, operation, worker and process, revalidates
  destructive phases, and cannot clear or terminate a later action. Preserve Stop
  during resolution. On Windows terminate the original Popen handle and checked
  descendants, never an exited process's PID. Verify real fixture children and
  delayed callbacks with `direct/verify_operation_lifecycle.py`.
- Explicit close during Compile or pre-write Upload requests cancellation and
  waits for both the operation worker and owned child to exit through one
  parented Qt timer. Never treat a live resolving/cleanup worker as stale busy.
  Scope deferred close to its session/worker; a newer operation, write phase or
  bounded-wait expiry keeps the workspace and editor buffers open. Verify with
  `direct/verify_operation_close.py`, mocking hardware, settings and panel cleanup.
- Confirm serial loss in the operation worker even while tool output is quiet.
  Scope failure to the captured session, port and Popen; stop/reap only that
  child and fail without replaying upload/erase/reset or auto-resuming serial.
  Ordinary Compile remains hardware-independent. Preserve declared USB bootloader
  handoffs and observed Espressif native USB (VID 0x303A) with bounded grace;
  require matching USB identity and exclude programmers that need no serial port.
  Keep loss handling off Qt; connection failure leaves the workspace open. Verify
  quiet real children, stale ownership, handoffs and upload/reset integrations
  with `direct/verify_connection_loss.py` using mocked serial enumeration.
  Keep programmer output draining after consumer/reader failure so a healthy
  child can finish without pipe backpressure. Use native available-byte drainage
  only when its reader is absent or dead; retain transport polling and never
  kill a healthy write for output silence. Verify real harmless large-output
  children and reader startup failures with `direct/verify_process_drain.py`.
- Serial Send uses one persistent worker with a 16-message / 256 KiB active and
  pending budget, a 64 KiB per-command limit and a finite 1-second driver write
  timeout. Capture generation, connection identity, port and baud. Reject without
  waiting for the serial state lock on Qt and retain rejected input; clear only
  after queue acceptance. Never call unbounded driver flush or retry partial/
  failed writes. Discard old pending commands on disconnect, port/baud change or
  shutdown. A failed send closes only its captured connection off the state lock;
  stale failures cannot disconnect a replacement. Verify blocked-driver GUI
  responsiveness, queue bounds, partial/stale delivery and input retention with
  `direct/verify_serial_send.py`, plus reader/delivery fixtures. A misbehaving
  native driver must not create extra workers or unbounded pending commands.
- Board/library archive downloads use bounded connect/read waits and available-byte
  reads so cancellation remains responsive on both stalled and trickling streams.
  Retain source/checksum/validator-bound partial checkpoints after interruption;
  only an explicit Download retries or resumes with validated HTTP ranges.
  Preserve verified archives and installed payloads until replacement succeeds;
  interrupted downloads cannot trigger preparation or readiness. Verify real
  loopback disconnects, stalls, cancellation and resume ownership with
  `direct/verify_download_interruption.py` and browser loading fixtures.
- Bootstrap PlatformIO managers use temporary, serialized HTTP connect/read
  bounds, preserving shorter explicit limits, proxies and TLS. Restore the
  adapter after failures; never alter installed packages or impose an output
  silence deadline on local builds/extraction. Monitor board-pack output off
  GUI with bounded queues and waits after EOF/child exit. A closed Setup cancels
  its captured process tree and cannot certify readiness or launch a workspace;
  retain the package-store lease and host lifetime until every owned writer
  stops, even if termination is delayed or denied. Verify local children,
  effective manager HTTP calls and restoration with
  `direct/verify_bootstrap_interruption.py` and Windows board setup fixtures.
- Bootstrap application source updates check the canonical GitHub `main` branch
  before a standalone Windows or native Ubuntu launch. Stage a shallow clone
  under per-user state; verify its HTTPS origin and exact API-selected commit
  before atomically replacing application-owned source. If Git is unavailable,
  use only GitHub's immutable archive for that same commit. Do not hydrate Git
  LFS installer payloads. Preserve settings, sketches, caches, runtimes,
  installers, catalog data, user instructions and active launchers; never touch
  a Git working copy. Defer refresh while a workspace is active. Windows
  retains its update worker until it stops and
  restarts through a child process, because Windows' exec family does not quote
  arguments and a folder with a space would break it. The updating process still
  holds `launcher.lock`, so the child (`--resume-application-update`) adopts it
  only when its actual parent owns it (`_adopt_bootstrap_slot_handoff`); an
  ordinary claim saw a live owner, said "already starting up" and exited, leaving
  nothing running. An early-exiting child returns the lock to the parent. GitHub archives list their
  wrapper folder first, so fixtures must too. Ubuntu re-execs `direct/ubuntu/run.sh` with a one-shot resume marker. Use
  finite check/clone/archive time budgets. This source refresh is not a
  packaged-release qualification. Verify isolated preservation, rollback,
  source path and Bootstrap wiring with `direct/verify_app_update.py` and
  `direct/verify_ubuntu_launcher.py`.
- The AVR packages hold about 55,000 of the store's 104,000 files in under 600 MiB
  (MegaCore: 19,309 files in a 2.7 MB archive), so that stage is filesystem work,
  not network. `bootstrap_file_pool.py` runs extraction, native `copy2`, both
  independent hash passes and deletion concurrently within the storage worker
  limit. `Package files:` lines drive the progress row across what used to be a
  silent wait after `Unpacking 100%`. Keep native copy semantics: only the
  dispatch is parallel. `_ParallelTarWriter` uses tarfile's own data filter;
  enter `parallel_archive_writes` outside `archive_paths`, whose Windows check
  must run after queued writes finish. `ensure_board_toolchains` and
  `_prewarm_pio_platform` are not on the default Bootstrap path. Verify with
  `direct/verify_bootstrap_file_pool.py`, which injects a per-file wait.
- The seed asset's first 942,585,255 bytes are unused `.cache` and `.tmp` entries.
  `_download_release_packages` fetches only the tail against a pinned SHA-256, and
  `open_release_tail` refuses reads below it. A cached complete archive or any
  range failure uses the original full download. Any new seed asset needs new
  pinned size, offset and digest values, and should omit those entries.
- Python dependency downloads/installs can be quiet with progress disabled.
  Use package-aware finite monotonic budgets, never stdout-silence retries.
  Cancellation must stop owned descendants before retry or package-store release,
  including fresh Windows runtimes without psutil. Retain bounded diagnostics,
  actual elapsed time and stop reasons; keep PlatformIO phase timings separate.
  Verify real quiet/deadline/cancelled children with
  `direct/verify_bootstrap_pip_monitor.py` on native Windows and Ubuntu. Benchmark
  only owned package fixtures using `direct/verify_bootstrap_io_performance.py`;
  byte-read reductions or warm local timing are not full cold-start qualification.
- Install `GuiGarbageCollector` before backend/window construction. Disable
  automatic cyclic GC for the workspace lifetime; collect only on the GUI thread
  between events, outside modal/nested loops, at bounded intervals. Ordinary
  refcount cleanup remains immediate. Stop its timer at shutdown; do not collect
  from eventFilter or backend workers. Verify with `direct/verify_gui_lifetime.py`
  and the real runtime renderer fixture.
  The standalone Library & Board Browser and its native fixtures use the same
  collector before constructing dropdowns; retire its timer in the entry's
  finalizer. Readability fixtures must also match the workspace's GC policy.
- Build and Serial Auto-scroll follow whenever enabled except during a mouse
  hold; release (also outside the view/lost grab) returns to the end only if
  output arrived during the hold, else stays where dropped. Auto OFF retains
  the reading anchor. Omit only the routine unexpanded ESP32 objcopy recipe and
  quiet build notice, preserving diagnostics and cancellation polling.
- On ESP bootloader sync, replace the BOOT hint row with plain success for
  numbered attempt 1; add the release-BOOT reminder only for attempts 2–10.
  Use the worker's actual attempt counter, never infer retries from esptool dots.
- Route Serial Monitor Reset target warnings to `serial:log`; build/upload and
  firmware reset checks retain `console:log`. Missing selection asks for a board
  in Controls without suggesting a package repair. Keep rejection before any
  serial clearing, worker dispatch or hardware pulse.
- Reviewed AVR and exact ESP8266 Arduino checks share one bounded worker pool
  after installers complete. Source/package signatures must match; unknown/native
  builders remain serial. Failure cancels siblings and leaves readiness uncertified.
- Ordinary compile/upload use `_board_workspace_dir()` for the exact board,
  framework and `compiled_cache.host_namespace()` (native OS/architecture).
  On Windows only, launch Compile/PlatformIO upload through
  `windows.compiler_working_directory` for workspaces longer than 100 UTF-16
  units. Use a verified create-only junction under `.mcuflasher-app/builds`;
  canonical caches, receipts, Clean and sources retain their original paths.
  Never adopt/repoint unrelated alias material or fall back to a known long
  compiler path on failure. Verify native GCC dependency output and exact-board
  receipt retention with `direct/verify_windows_build_paths.py` and the cache
  verifier. Keep native Ubuntu path behavior unchanged.
  Keep generated INI, staged sources and `.pio/build/mcu_env` output in that
  workspace; never accept flat `mcu_env` or display-name-only metadata. Per-board
  successful receipts bind source bytes, normalized build configuration and
  SHA-256 firmware images and configured library collections. Hash library
  recipes/assets as well as sources, bound scans to 40,000 entries / 256 MiB,
  and compare the pre-build signature before certification. Do not deserialize
  SCons databases as dependency receipts. Check staged/root sources and
  invalidate the selected receipt before rebuilding without removing other
  boards' objects. Explicit Clean also empties the shared object cache unless
  another build holds the package store. Keep a separate pre-build input signature across failed
  source builds; changed configuration/library bytes retire only the selected
  objects so coarse timestamps cannot leave stale library code. Exclude only
  upload port/speed and monitor speed from build
  config validation. Arduino CLI uses its own certified subfolder and read-only
  availability check. A → B → A, restart and framework return must restore Skip
  Compile; dirty buffers, failed builds and altered images must reject reuse.
  Verify with `direct/verify_board_build_cache.py`, board-family/upload fixtures
  and isolated actual Compile-button AVR probes; never migrate a live cache.
  Upload may skip the second PlatformIO build with the documented `nobuild`
  target only after final source/dependency/output byte validation. Reuse the
  initial decision within its operation without repeating intermediate library
  scans; never carry that validation across operations or remove final checks.
  Hard/Soft Reset share application-owned exact-board/framework/native-host
  allocations and bounded template/output receipts, independent of sketch
  projects. Avoid equal template writes. Project Clean preserves these shared
  reset builds; failed writes never trigger a replay. Non-ESP resets build and
  certify first, then upload with `nobuild`, so a failed upload keeps the build.
- PlatformIO deletes `.pio/build` whenever its project checksum changes, and
  every `PLATFORMIO_*` option in the environment feeds that checksum. Compile
  once removed `PLATFORMIO_BUILD_CACHE_DIR` while Upload kept it, so each action
  wiped the other's objects and `nobuild` then lost the firmware. Launch all
  actions through `platformio_build_env.build_environment` with `RUN_OPTIONS`
  (`--disable-auto-clean`). A mocked compiler cannot catch this class of bug:
  run `direct/verify_incremental_builds.py`, which drives the real compile
  worker and real PlatformIO and counts compiler lines, without any hardware.
- `platformio_build_hook.py` runs through `PLATFORMIO_EXTRA_SCRIPTS`, leaving the
  generated INI unchanged. Pre: `CacheDir` shares identical objects across
  sketches and after Clean, while each workspace keeps its own SCons database;
  `prune_object_cache` bounds it at 2 GiB by least-recent use. Post: records the
  libraries PlatformIO's finder selected. `compiled_cache.input_signature` then
  hashes only those trees, so unrelated downloads cannot retire objects or stop
  Skip Compile. Without a record it covers every configured collection. Trees
  over the 40,000-entry / 256 MiB budget disable reuse and never fail a build.
  `library_bytes_changed` retires objects only for a library present on both
  sides with different bytes; SCons handles configuration and dependency-list
  changes. Workspace keys use compile-relevant board fields only: catalog
  scores, source folders and manifest spellings change on refresh and used to
  rebuild every sketch and reset firmware.
- Compiled bytecode lives under `bytecode_cache.cache_directory`. The launchers'
  `-B` keeps the installation clean, but a non-empty PYTHONDONTWRITEBYTECODE,
  including `"0"`, also disables writing. Nested guarded children install a lazy
  finder, so tools such as esptool no longer import PlatformIO just to start.
  Verify shared reset reuse/tampering and project independence with
  `direct/verify_reset_build_cache.py` alongside the sketch cache, action and
  upload verifiers. New host-qualified reset receipts may require one initial
  build; never adopt or delete unqualified live legacy reset trees.
- Bootstrap recognizes only the exact standalone upstream UF2 already-added
  message as `UF2 bootloader image already included.`. Present it as a normal
  informational summary once per stage, preserving active package progress and
  bounded snapshot deduplication. Normalize builder display records for Windows
  and native Ubuntu without editing installed tools or host resources. Preserve
  original durable logs/failure tails, missing-image warnings, augmented or
  source-prefixed diagnostics, explicit failure context and nonzero exit failures.
  Verify with `direct/verify_offline.py` and `direct/verify_builder_output.py`.
- Verify with `direct/verify_project_search.py`, `direct/verify_ai_changes.py`,
  `direct/verify_offline_mode.py`, `direct/verify_sessions.py` and the existing
  runtime/terminal/responsive/performance checks. Mock all live persistence,
  hardware and installers; captures belong in temp/. Native Ubuntu and physical
  compile/upload remain separate verification requirements.

## Platform Scope

- Require native Ubuntu 24.04 or newer using installed OS-release version numbers.
  Keep `src/modules/ubuntu_release.py` and `direct/ubuntu/release_guard.sh` admission
  before runtime handoff, setup, repair, missing-Python rescue and service startup.
  Missing/malformed data fails explicitly; rejection never cleans or migrates
  user resources. Older-release fixtures test rejection only. Verify with
  `direct/verify_ubuntu_release.py`; native application checks target supported hosts.
- Windows 10/11 uses `src/_python`, the working copy `run.vbs` makes of the committed `src/python-runtime`
  (Python's embeddable package, never the full installer or winget), plus Windows `env`; Ubuntu
  24.04 and newer use Bash and `.venv-linux`. Preserve Windows resources
  during Ubuntu work and cleanup. Recover missing runtime files from a known
  working copy without replacing shared source, settings or protected caches.
  Windows health probes use isolated Python and WSH clears inherited Python
  settings before launch; an installer exit code alone cannot certify repair.
  Verify host selection and native moved-venv repair with
  `direct/verify_private_runtimes.py`. Check the bundled Windows Python
  installer separately from a hosted Python environment.

- Every board of a downloaded web-index package is prepared (owner, 2026-12-25: "make it more dynamic and supports
  all to download and prepare without an issue"). PlatformIO builds a board it has exactly; any other builds with its
  package's own core through Arduino CLI. There is no list of allowed boards and no opt-in, so never bring back the
  UNO Q / Pico 2 allowlist or its chooser. `arduino_board_selection.row_allowed` only checks that a row's package,
  board and FQBNs name one target.
- A family that names its chips in a Tools menu (`ATtinyX5` with `cpu=attiny85`) is one board per chip, with the ID
  `ATtinyX5:cpu=attiny85` and so the FQBN `attiny:avr:ATtinyX5:cpu=attiny85` (`board_catalog._declared_models`). Only
  the vendor's default chip keeps the family's saved name and USB IDs. The names in an index are for people: they
  become rows only when the archive declares no board at all. Verify with `direct/verify_board_declarations.py`.
- A core prepared through Arduino CLI compiles one test sketch per chip and shares one certificate (`fqbns`). Cores
  that boards borrow from (`build.core=arduino:arduino`) are installed too, and a drive without room for the unpacked
  compiler is named before the download. Bootstrap repairs a core that was prepared before; only the downloader's own
  request installs a new one, since the ESP32's is gigabytes.

- Apply the saved package Offline Mode at both Windows and Linux root entry points
  before the first runtime activation. Never default a Windows launch into Offline
  Mode when its setting is off. Verify both root entry paths and
  inherited markers with `direct/verify_offline_mode.py`, plus the actual first
  launch's saved/active mode evidence.
- Native Ubuntu package planning omits only the reviewed optional
  `platformio/tool-mconf @ ~1.4060000.0` when no selected configuration requires
  it. That ESP32 menuconfig release has Windows archives only. Preserve required
  declarations, custom owners/sources, newer versions and the Windows plan.
  Verify these boundaries with `direct/verify_offline.py`; first-run validation
  must also execute the complete default Bootstrap from empty isolated stores.
- Use the opt-in `direct/verify_ubuntu_first_run.py --execute` under Xvfb for
  native launcher -> empty private runtime/store -> full default Bootstrap ->
  real Monaco workspace -> prepared launch -> ESP32 Compile -> runtime checks.
  The probe copies sources/assets, redirects fixture home paths without changing
  HOME and blocks serial access. Real installers are confined to temp; never
  repair the live store for verification. `--allow-small-runner` is an explicit
  CI-only fixture CPU admission override, recorded in its result.
- Keep host implementations in separate files: `main/platforms/windows.py` owns Windows paths and executable discovery; `main/platforms/ubuntu.py` owns native PlatformIO paths and POSIX process sessions. `main/core/toolchain.py` is the stable host-selecting API, and `main/core/build_resources.py` shares CPU/RAM/storage budgets. Core exports stay lazy to avoid Ubuntu-first import cycles and unnecessary board discovery. Runtime must never import bootstrap installers.
- Windows uses the private portable Python runtime and `direct/windows/run.vbs`. Ubuntu uses `.venv-linux`, `direct/ubuntu/setup.py`, `direct/ubuntu/run.sh` and `direct/ubuntu/requirements.txt`. Older direct launch/setup paths remain compatibility forwarders. Detect the host through `src/modules/platform_runtime.py`; never run Windows executables or copied Windows PlatformIO packages on Linux. Ubuntu replaces inherited foreign package/cache/interpreter paths and uses native uploads for every family; setup repairs only the local venv.
- Host runtime, toolchains, package/cache/temp paths and readiness certificates
  must remain separate. Windows setup/build refresh binds every PlatformIO
  resource directory and interpreter to its local Windows store; inherited
  Ubuntu paths cannot override package/platform locations. Ubuntu retains its
  XDG native store and clears copied Windows interpreter hints. Keep these
  environment policies in their respective host implementations. Verify both
  directions and disjoint resource selectors in `direct/verify_platforms.py`,
  and reject foreign-host certificates in `direct/verify_offline.py`.
- Ubuntu entry, Bootstrap and build preparation clear `PYTHONEXEPATH`,
  `PIO_PYTHON_EXE`, `PLATFORMIO_PYTHON_EXE` and `PLATFORMIO_PENV_DIR` before
  native PlatformIO children start. Verify the actual PlatformIO Python
  selector, not only environment membership. Accept only absolute native XDG
  roots; copied Windows and relative values fall back to the account defaults.
  Missing-system-Python recovery uses the documented terminal argument
  separators, including Alacritty `-e` and kitty/gnome-terminal `--`.
  On validated Ubuntu 26.04+, prefer installed Ptyxis with `--standalone --`
  for desktop Bootstrap/repair in both `launch.py` and missing-Python `run.sh`
  recovery. Keep the existing fallback order and Ubuntu 24.04 preference,
  preserve literal project/repair arguments, and never install a terminal as
  part of selection. Shell selection uses parsed release values published by
  admission, overriding inherited values. Verify with isolated launcher/system
  setup fixtures; use only a harmless recorder for an installed-terminal probe.
- Install the workspace's GUI garbage collector in Qt verification fixtures
  before creating widgets or workers, including project, cloud, developer and
  performance checks. Keep automatic cyclic collection out of Qt callbacks and
  background allocations. A dead or failed project-terminal renderer closes
  only its own PTY; retain the tab and never replay input or start a replacement
  automatically. Reconcile the supervisor's original Popen handle after
  descendant reaping so normal signal shutdown does not report a live child.
- Linux cloud/developer fixtures finalize normally with the compatible Qt
  range. Do not restore their old `--no-finalize` workaround to conceal a native
  binding defect. Existing WebEngine/runtime probes have separate teardown
  constraints; failed assertions and surviving-worker checks remain failures.
- Developer reading text coalesces font/style/content measurement through a
  parented single-shot timer. Never mutate its separate QTextDocument from a
  QTextEdit font/style virtual callback; schedule a refresh after native event
  dispatch and reuse the last completed heights in pending geometry queries.
  Preserve the displayed document, literal copy,
  selection and bounded reading-height/scroll behavior through that refresh.
- Use direct/verify_qt_binding_lifetime.py to isolate native Qt binding lifetime
  failures from app services; run older mutable-None Python in a fresh process.
- Ubuntu Python 3.10/3.11 must resolve PySide6 below 6.12; the native Linux
  6.12.0 wheel loses None references in application-free setters and callbacks.
  Keep Python 3.12+ on its current Qt range. Validate installed compatibility
  before native widget imports and invalidate stale readiness so launch repairs
  affected environments. CI covers supported Ubuntu's native Python and custom 3.11; this ABI fix is shared
  by supported hosts and must remain.
- Monaco startup owns one initial project-load promise. Host WebChannel
  initialization must not trigger a second disk load after dirty restoration.
  Bind recovery reads/acknowledgements to the original document's renderer
  token and verify every recovered model's current text before clearing host
  snapshots. Stale-page acknowledgements must fail; keep explicit project/Pull
  reload separate. Verify deterministic races with
  `direct/verify_editor_recovery.js` and real recovery/Pull with
  `direct/verify_runtime.py`.
- Keep maintenance resource plans in the respective `cleaner/windows/` and
  `cleaner/ubuntu/` implementations. Preview is the default; explicit cleanup
  preserves settings, sketches, protected project caches and recovery. Follow
  `mcu-flash-project-hygiene` for ownership, link and native shared-store checks;
  verify only disposable fixtures with the two maintenance verifiers.
- Ubuntu's root `MCU_Flasher` is a compiled native amd64 executable; root `MCU_Flasher-arm64` is the compiled ARM64 executable for Raspberry Pi and other ARM64 computers. Ship both with executable permissions beside the application folders, built from `src/launcher_ubuntu.c`; users double-click the matching CPU's file. The October 16 correction replaces the earlier Bash root entry. `direct/ubuntu/build_launcher.sh` defaults to `MCU_Flasher` on amd64 or `MCU_Flasher-arm64` on ARM64, accepts an explicit output path and rejects Windows `.exe` outputs. Resolve the executable's folder rather than cwd and forward literal arguments without shell interpolation to `direct/ubuntu/run.sh`. Keep `bash direct/ubuntu/run.sh` as a fallback for either CPU and keep native launch independent of Python so missing-Python recovery still works. `direct/ubuntu/launch.py` checks native dependencies/private readiness, opens a first-run Bootstrap terminal only when needed, and launches the workspace with `.venv-linux`. `--check` stays read-only and opens no dialogs. The optional local folder shortcut resolves the standalone Desktop Entry `%k` filename/local URI through fixed Bash code, decodes URI escapes once and invokes `/bin/bash` with literal path/Repair arguments; never interpolate a path into source or use eval. Keep the shortcut beside the app, without a stale `Path=`. Only the optional Applications entry stores absolute paths and needs regeneration after moves with `bash direct/ubuntu/run.sh --install-shortcut`. Verify emitted shortcut decoding, relocation and argument forwarding in `direct/verify_ubuntu_launcher.py` using isolated shell fixtures; native GLib checks are separate. Verify executable ELF CPU identity, permissions and actual desktop MIME recognition; source or cross-build checks do not prove native execution of the ARM64 binary. Source `afe091a` verifies the shipped native ARM64 executable through fresh Bootstrap, warm GUI launch and ESP32 compilation on both LTS runners; hosted CPU checks do not prove physical Pi USB/graphics. Preserve native `execv` failure status before diagnostics and compile with strict warnings. Keep Windows launchers, installers and dependency ranges unchanged.
- Ubuntu icon registration uses `src/assets/mcu_icon.png`, the exact existing 256px PNG embedded in `mcu_icon.ico`, without a prototype dependency. Explicit shortcut generation registers it under the user's XDG hicolor icon tree, then emits `Icon=mcu-flasher` in both shortcuts. Validate absolute XDG paths and read the source before any write; report registration errors and skip unchanged writes. Preserve `%k` relocation; regenerate on another machine/account and refresh the fixed menu entry after moving. Set Qt's Linux desktop filename to `mcu-flasher` before windows; X11 `StartupWMClass=MCU Flasher by Naph` matches the measured Qt class. Verify isolated generation, exact PNG reuse, native theme loading and identity; never install into the live user account during verification. Raw ELF files can retain the desktop's generic executable icon; keep Allow Launching guidance. Python/icon changes require no ELF rebuild or runtime reset. Do not replace production wrappers with the incomplete Rust/Tauri prototype.
- Windows and Ubuntu Bootstrap prepare the default boards' platforms, tools and libraries even in Online Mode; SCons-only runtime preparation cannot resolve or compile ESP32 Dev Module and other retained declarations. Both pass `offline_bootstrap.py --auto` (quick board stage); Offline Mode and an explicit plan use the full configured-plan path and its certificate, and the saved mode is preserved. Other boards' tools arrive with their first Compile (`_prepare_target_tools`, on Windows too). Windows `startup_ready` and Ubuntu launcher readiness upgrade old SCons-only installations automatically. Verify Windows Online/repair/source/failure paths with `direct/verify_windows_board_setup.py`, mocking all installers. Use `direct/verify_target_resolution.py --compile-native-esp32 temp/.../core` for an explicitly provisioned native fixture and the actual Compile button; isolate package leases/events and all persistence under temp, never upload during verification.
- `direct/ubuntu/preflight.py` checks native libraries/tools before setup mutations and validates Qt6/PySide6/WebEngine plus Qt5/QScintilla in separate processes. Its `SYSTEM_LIBRARIES` holds the libraries of both displays, X11 and Wayland, for every CPU, and `fedora_packages.py` and `direct/UBUNTU.md` name the same ones. Missing system packages enter Ubuntu Bootstrap automatically. `system_setup.py` refreshes apt indexes and installs only detected, allowlisted prerequisites (including Ubuntu's ALSA package rename) through visible OS-owned sudo/pkexec authentication. Elevate only absolute apt-get commands; keep setup Python and the GUI under the desktop user. Recheck prerequisites before private setup; stop on cancellation, apt errors or failed rechecks without automatic retries. `run.sh` can install missing system Python through the same visible terminal flow; `--check` never authenticates or installs. Admit only 64-bit amd64/x86_64 or ARM64/aarch64; run the shell CPU guard before missing-Python rescue. ARM64 uses PySide6 wheels and release-matched Ubuntu PyQt5/QScintilla/SIP through the narrow private-venv import hook in `arm_qt5.py`; never enable broad system-site-packages. Detect copied CPU receipts/native extensions before pip, force reinstall foreign Ubuntu requirements, and validate actual ELF identity before accepting runtime or managed tools. Keep amd64 wheel and Windows dependency paths unchanged. Verify ARM bootstrap fixtures with `direct/verify_ubuntu_arm_bootstrap.py`, CPU/tool boundaries with `direct/verify_ubuntu_architecture.py`, and native LTS execution on a real ARM64 Ubuntu machine; fixtures do not prove physical Pi USB behavior. Repair only owned venv interpreter links; preserve packages and refuse external symlink paths/unrecognized content. Verify with isolated `direct/verify_ubuntu_bootstrap.py`, `direct/verify_ubuntu_system_setup.py` and `direct/verify_ubuntu_launcher.py`; mock apt/elevation and do not run live setup during checks.
- Ubuntu alone constrains Click to `>=8.1.8,<8.2` while PlatformIO uses parsing APIs deprecated in Click 8.2. Keep requirements and `check_platformio_click_compatibility` aligned; validate metadata before native imports and route incompatible existing environments into Bootstrap repair. Verify real missing-platform CLI dispatch with deprecations treated as errors. Do not suppress warnings or change Windows dependency ranges.
- Cloud working-folder guards reject directory junctions on Windows Python 3.11 using the lstat mount-point reparse tag when `Path.is_junction` is unavailable. Preserve the modern method, Ubuntu behavior and ordinary/cloud-placeholder folders. Keep the real native Windows replacement regression and isolated old-Python cases; never follow redirected replacement roots.
- Ubuntu folder/source pickers use parented Qt dialogs. POSIX PTY input drains a bounded nonblocking byte queue, retaining partial writes, UTF-8, capability replies and paste. Report an input rejected by the 4 MiB bound; never replay queued input after close. Verify Linux pickers and a real local PTY with `direct/verify_ubuntu_runtime.py`, without hardware or authenticated assistant commands.
- The Assistant's startup and readiness come from xterm's parsed cells in `src/editor/assistant_readiness.js`. Fit the configured terminal before starting the PTY. Windows waits for the attached pane dimensions before starting ConPTY and throttles delivery until xterm parses output. Reveal the first rendered interactive frame and keep the loading badge until readiness. The alternate screen, mouse capture or bracketed paste from an inline CLI identifies the interactive frame. Leave blank frames, graphics probes and ordinary startup text behind the still loader. Check the session generation on readiness. Share scrollback, clipboard and link handling with the Project Terminal. Keep plain-text access after 8 seconds of silence and **Show startup output** after 15 seconds. Windows re-covers on the private OSC 7337 that announces `/exit`. Keep the `cmd.exe` supervisor (`do @(`) from echoing. Verify with `direct/verify_assistant_startup.py`, including real POSIX animation frames and the Chromium fixture for the Windows page.
- Ubuntu's AI pane is `main/qt/posix_ai_panel.py`: the agent list, then the chosen agent's interface in one protected native PTY. Keep `posix_terminal_panel.py` as the separate project terminal that starts empty until New Bash. Hide/reveal retain the same assistant session and independent container closes are ignored; owning workspace shutdown tears it down. An assistant that the person ends (`/exit`, `/quit`, Ctrl+D: a typed exit, or status 0 once its interface was up) closes its session and the agent list comes back, on Windows through the `left` phase of `view.json`; only a crash starts it again. Bound unexpected exit recovery to two restarts per minute, then show Retry OpenCode. Discover native OpenCode off the GUI thread through `main/platforms/ubuntu_opencode.py`, using account PATH and standard user directories without shell startup or downloads. Preserve the Windows assistant path. Verify discovery/lifecycle with `direct/verify_ubuntu_opencode.py` and `direct/verify_ubuntu_ai_panel.py`; run its `--native-renderer` probe under xcb/Xvfb with real Qt/PTY and a fake CLI, never authentication, AI requests, hardware or live caches.
- Bootstrap installs OpenCode only when none exists and never updates, reinstalls or redownloads a working or running one (no OpenCode in `run_update_checks`). Detect by files and running processes, never a `--version` probe: OpenCode open in a terminal made the probe fail, so Windows reinstalled over a locked exe and Ubuntu replaced its binary. Windows `_existing_opencode_installation` adds a psutil-free Toolhelp scan; Ubuntu keeps a certificate-hash-matching owned binary or any discovered CLI. An npm shim counts only while the `bin/opencode.exe` it launches is a real PE, not opencode-ai's sub-1 KB postinstall placeholder (`src/modules/opencode_npm.py`). Only a damaged npm install with no OpenCode running is repaired (`_repair_damaged_opencode`): `npm uninstall -g @opencode/cli` and `opencode-ai`, delete `%APPDATA%\npm\opencode*` files, `npm cache verify`, `npm install -g opencode-ai@latest` with scripts on, then `opencode --version`. npm runs up to 20 minutes for the ~200 MB platform packages and a stopped npm has its whole tree ended, never followed by a second npm. OpenCode never stops the app: when it is damaged offline, missing offline or could not be downloaded, MCU Flasher opens with a warning and the next start tries again. `_ensure_opencode_config` never rewrites a `config.json` it cannot parse. Verify with `verify_bootstrap_updates.py` and `verify_ubuntu_opencode_setup.py`.
- Ubuntu Bootstrap verifies or prepares native Arduino CLI and baseline OpenCode releases through `direct/ubuntu/arduino_cli.py` and `opencode_setup.py`. Pin official archive hashes, safely extract only the native executable, serialize installation, certify and atomically promote owned `.ubuntu-tools/` files; preserve external installs, account/auth state and prior working tools on failures. Bootstrap includes esptool in the private runtime plus ripgrep and both clipboard backends. Keep pip destination/configuration isolation Ubuntu-only, retaining download proxy/certificate settings. Verify isolated release fixtures and system prerequisites without live provisioning.
- ARM64 Qt wheels require Ubuntu media/compression libraries beyond the amd64
  prerequisite set. Use `preflight.system_libraries()` in native ARM runs and
  Bootstrap; retain the reviewed ELF dependency mappings, including Opus,
  Minizip, Snappy and WebP. Check the CPU of every required Qt ELF before `ldd`,
  aggregate missing linked libraries before native imports, and never fix a
  missing-library failure by preinstalling it only on the test machine.
- Ubuntu reset command spelling is selected from the prepared esptool distribution's major version: use v5 `erase-flash`/`image-info`, retain v4 names, and preserve Windows command strings. Native chip probing uses the nondeprecated `connect_first_available` alias target when available, with the same exact port and retry arguments; v4 retains its legacy connector. Verify with `direct/verify_ubuntu_resets.py` under deprecation warnings as errors, local image bytes and command help only; never open hardware to audit deprecations.
- Native Ubuntu PTYs use `ubuntu_pty_process.py` to allocate `openpty` descriptors and launch private Python's standalone `ubuntu_pty_supervisor.py` through native `Popen` session setup. Never use Python `fork`, `forkpty` or a `preexec_fn` inside the threaded Qt process. The fresh supervisor acquires its controlling terminal and foreground process group, then establishes Linux child-subreaper custody before spawning; keep cwd/env/stdio and terminal signal/job-control behavior, restore inherited ignored signals in the child, and bound identity-checked descendant cleanup/reaping before EOF. This must cover detached tools whose CLI already exited. Fail visibly without spawning an unowned command if custody cannot be established. Do not return from `finally` during close: reap the owned child while preserving descriptor-close errors. Verify mocked close/escalation/error propagation with `direct/verify_native_pty_close.py` on either host. Verify threaded launch, controlling tty, resizing, failed-launch descriptor cleanup, actual detached children, exit status, Ctrl-C and Bash job control through the isolated PTY lifecycle fixtures with warnings treated as errors; never signal a dead leader's reused PID.
- Native assistant preparation must finish project guidance and the exact requested durable hardware-state revision off Qt, never accept an older revision for the same folder. `ubuntu_pty.py` bounds passive prompt observation and keeps process discovery/persistence off GUI while forwarding original input unchanged. Close owned tool descendants through checked process identities outside Qt, including tools with separate sessions. Native CLI focus disables only Linux workspace shortcuts; restore them on editor focus. Renderer termination retains the protected assistant card and requires explicit fresh-session Retry without replay. Verify `direct/verify_ubuntu_pty_lifecycle.py` and `verify_ubuntu_ai_panel.py --workspace-renderer` with mocked metadata, real local fixture PTYs and offline Monaco; preserve Windows controllers and shortcut behavior.
- The native Download Manager reserves same-account, per-checkout IPC before constructing Qt or caches, wakes the existing instance and drains bounded commands without blocking the GUI. The window watches `DownloadManagerChannel.fileno()` with `QSocketNotifier` and no idle timer; incomplete clients alone retain their finite deadline timer. macOS has no abstract sockets, so it uses a path socket in the per-user temporary folder, checks `LOCAL_PEERCRED` and clears a crashed owner's file. Final-workspace close excludes live sibling processes from the same checkout before requesting internal quit, and closes only owned sample viewers. Keep Windows HWND/trigger logic unchanged. Verify `direct/verify_ubuntu_download_manager.py` with isolated socket/child/Tk fixtures and `direct/verify_library_samples.py`; never open a live installer for verification.
- Ubuntu port enumeration uses `main/platforms/ubuntu_ports.py` metadata to omit blank/N/A entries without real device details. Preserve meaningful descriptions or use supplied product/interface/manufacturer/hardware IDs; bare tty names and link paths are insufficient. Filter in the backend scan so startup, refresh and hotplug caches agree; never open/probe a serial port to populate the picker. Keep Windows enumeration/registry and upload/reset presence checks unchanged. Verify with isolated `direct/verify_ubuntu_ports.py`, mocking enumeration, persistence and hardware.
- Ubuntu build/upload presentation lives in `main/platforms/ubuntu_logs.py`, selected only on Linux. Reuse the Windows box/image-progress renderers without changing Windows routing or programmer commands. Show exact selected target/framework plus actual PlatformIO platform/hardware/package metadata, the UPLOADING banner, actual esptool chip/features/crystal/MAC details and a success-only Upload Summary. Never probe a board to fill logging fields; nonserial transports omit serial speed. Map strict esptool 4 progress addresses before invoking the shared helper, retain unknown/diagnostic output and bounded metadata, and preserve the native worker's write/cancellation gate before presentation. Verify through `direct/verify_ubuntu_logging.py`, `direct/verify_build_log_routing.py` and mocked native-worker checks in `direct/verify_platforms.py`; transcript replay outputs belong in temp/.
- Pointer recovery must not install Python filters on QApplication on either host: wrapping private Qt/WebEngine objects can reenter Shiboken and crash during creation or teardown. Watch constructed owned widgets, queue child-polish/reparent scans after event dispatch and release unowned/deleted wrappers. Linux log mouse-release observation uses the same local scope; preserve Windows log filtering and release/deactivation handling across dialogs. Verify a real native WebEngine event loop and both host registration paths with `direct/verify_ubuntu_event_filters.py`.
- Linux Build/Serial Clear must keep LogFollow's retained text cursors alive until Qt's native clear/finishEdit returns. Guard the synchronous scrollbar callbacks with the existing update depth, then reset following state; never drop pending cursor state from valueChanged during that edit. Preserve the Windows Clear path. The Ubuntu filter verifier also runs the long-stream/Clear/deferred-document-destruction plus syntax-completion crash regression in a fresh process.
- Python dependencies live in the target environment. Do not install Qt into the base runtime again after verifying env. Windows pip children use the same target interpreter through its verified short spelling (extended-path fallback), and a short physical temporary folder so wheel builders do not exceed path limits while canonicalizing core junctions. Do not use an extended-path TEMP for pip: sdist member names mix forward and native slashes. Keep installer temp routing scoped to Python; native compilers retain their own path contracts. Verify with `direct/verify_bootstrap_pip_paths.py` and an empty-runtime install fixture.
- Treat real sketch files and unknown user content as visible, user-owned data.
  Hide only known app-generated project metadata, and keep it writable.

---

## Glass, lines and interface size

Glass needs something to look through. Each theme has an out-of-focus circuit board in
`src/assets/glass/`: `<theme>.png` for what shows between panes and `<theme>-frosted.png` for what
shows through them. `direct/render_glass_scenes.py` paints a sharp board and defocuses it in linear
light, so highlights bloom and LEDs land as discs, which is what stops it reading as a gradient. Its
hues come from that theme's palette; light varies, not color. The application only loads the images.

`GlassScene` composes one cached pixmap per window: the scene, every pane's shadow, then for each
pane the frosted copy clipped to its rounded shape and its tint, reflection and rim. A repaint is one
blit. A live resize stretches what it has until the burst settles; moving only panes recomposes, and
a theme or monitor change redraws at once. `paint_scene(window, panes)` paints it from `paintEvent`.
`veiled=True` (`GlassDialog`, `GlassWorkspace`) makes a window one smoked sheet for content without
panes. `bar_pane`, `pane_for`, `pane_radius` and `pane_gutters` describe the panes.

Everything is translucent except what has nothing behind it. Reading surfaces use `glass_tokens`'
`reading`, with `QAbstractScrollArea > #qt_scrollarea_viewport` kept transparent or the frame and its
viewport each apply the smoke and leave a square block inside the rounded frame. A QWebEngineView
cannot show the window: a translucent page shows the clear color. So `index.html`, `terminal.html`
and `opencode.html` paint the same two images, and `PageBackdrop` sends the numbers that line them up
whenever the view or anything above it moves. Keep their CSS values equal to `glass_tokens`. Monaco's
`editor.background` and `editorGutter.background` are `#00000000` and xterm uses `allowTransparency`
with an alpha-zero `background`. A cover over a page calls `paint_cover`. Native child windows
(Windows terminal and assistant) and selected chips stay solid. Combo popups
paint a cached frosted scene within their own native window.

The scene can land under any surface, so inks are chosen against each surface's hardest point:
`glass_worst` in `main/core/theme.py`. `themed_log_colors(mode)` is for reading surfaces and
`glass_inks(mode)` for text straight on a sheet; both move a color clear of its surface when the
theme's own does not read there, keeping its hue. Dim ink is for wells only. If the scene or a tint
changes, `direct/verify_glass.py` recomputes the hardest points from the real images and fails until
`_GLASS_WORST` agrees. It also measures rendered pixels on each surface. Hold the frosted copy's light
with `frost_knee`/`frost_limit` rather than dimming a text color. Icon ink must not trust a gradient
or translucent brush: `_ink` returns the text color for those. A selected tab's icon comes from
`tab_icon`, which gives the chip its own ink through `QIcon.State.On`.

Nothing may leave its rounded sheet. A QToolBar ignores its stylesheet padding and its layout margins
must stay equal, so the clearance lives on the logo and right container and is counted once in the
toolbar's budget. `direct/verify_monitor_matrix.py` checks visible corners of every control against
the rounded shape on every emulated monitor. A stylesheet rule selecting from an ancestor property,
such as `compactPane`, needs the child polished as well, or it reports stale measurements.

All hosts use the Fusion base style with the stylesheet over it. Native styles measure controls
differently and fill in whatever a stylesheet leaves out, which is where stray lines come from:
Windows 11 drew a plain QFrame line in the text color, antialiased across two rows. Style every
QFrame line with its own `background` and `border: none` rule. Scope a widget-level stylesheet
with a selector whenever it has a one-sided border, or each child QLabel draws its own partial
line. Call `tabBar().setDrawBase(False)` after `setDocumentMode(True)`, which turns it back on.

Chromium's `--enable-low-end-device-mode` makes `SysInfo::AmountOfTotalPhysicalMemory` report
512 MB, which passes the check in `layer_tree_settings.cc` that selects RGBA4444 tiles. Software
raster ignores that, so no `--disable-gpu` fixture can see it. On a PC with a GPU, `#18283b`
became `(17,34,51)`, navy `#101b2a` became teal `(17,34,34)` and the tab row's gradient dithered
into stripes with steps of exactly 17. Always pair the mode with `--disable-rgba-4444-textures`.

A process-wide AppUserModelID only groups windows. With no shortcut carrying that ID, Windows 11
can show its generic icon while the title bar is right. `main/qt/taskbar.py` stores
`RelaunchIconResource` and the relaunch pair on the window with the window's own ID last, because
setting that ID is what tells the taskbar to read them again, and repeats this 500 and 2000 ms
later for first launches. Windows documents that the properties must be removed before the window
closes, so `hideEvent` clears them. Use `showEvent`/`hideEvent` overrides, not an event filter:
a dying wrapper skips its override, while a separate filter object stays callable in `~QWidget`.
Keep the literals in `launcher.py` and `mcu_flash_gui.py` equal to `APP_USER_MODEL_ID`.

`ui_metrics.interface_scale` picks 1.25 or 1.125 where a large logical desktop has physically small
pixels, .875 for a small logical desktop at 150% or more, and 1.0 otherwise, including when a
monitor reports nonsense. Qt reads `QT_SCALE_FACTOR` once while the application is created and a
monitor can only be measured afterwards, so Automatic applies at the next launch. The variable is
removed right after creation so children decide for themselves, and an existing value always wins:
verifiers emulate monitors with it. The result never takes an interface below one device pixel per
logical pixel, because Chromium underpaints there.

## Core Architecture Overview

Zephyr compatibility uses `src/modules/zephyr_compat.py` and its app-owned CMake
alias file, never edits to installed platform or framework sources. Apply only
verified same-hardware aliases with matching framework version and target
metadata; preserve explicit user aliases. For reviewed STM32 20.0.0/Zephyr
4.4.2, explicitly report the absent Ebyte E77, STM32F405 MicroMod and Oceanus-I
module Zephyr definitions. Keep their Arduino frameworks and exact identities.
Persist unavailable-framework reasons in the prepared catalog, overlay them on
local manifest discovery and reject stale framework choices. Unknown versions,
custom board roots or supplied aliases retain normal preparation checks.
Apply the same exact-version/source/manifest guards to the absent Olimex
STM32-H103 Mbed target in framework-mbed 6.61700.231105. Retain its other
frameworks and never substitute another board with the same MCU.

The application compiles, flashes and monitors exact PlatformIO targets through declared frameworks. ESP32, ESP8266 and AVR retain optimized Windows paths; additional resolved targets use native PlatformIO upload. New hardware needs compatible definitions and packages; do not promise arbitrary future boards. Native **PySide6** panels in `main/qt/` connect to `MCUWebBackendAPI` in `main/web_bridge.py`; `mcu_flash_gui.py` forwards startup.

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
     - `console_panel.py`: Original build journal with bounded streaming, retained-log copy and autoscroll.
     - `serial_panel.py`: High-performance real-time serial monitor with line ending selector, baud rate dropdown, timestamp toggle, and quick send bar.
     - `terminal_panel.py`: Multi-session integrated terminal panel supporting PowerShell (`pwsh`) and CMD tabs.
     - `posix_terminal_panel.py`: Native Linux multi-session Bash PTYs.
     - `posix_ai_panel.py`: Native Linux dedicated OpenCode TUI and protected assistant PTY.
     - `taskbar.py`: Per-window shell properties that name the taskbar icon on Windows.
     - `interface_size.py`: Whole-window scale through Qt's own factor.
     - `glass.py`: The cached scene and frosted sheets behind translucent surfaces, page alignment, and keyboard focus for tool tabs; no board banner.
     - `icons.py`: Original theme-aware circuit-chip and action vectors without emoji font dependencies.
     - `setup_components.py`: Cached glass cards, vector glyphs, status chips and compact determinate progress rows.
     - `ai_panel.py`: Collapsible OpenCode AI assistant side panel.
     - `compat_panel.py`: Board compatibility matrix and GPIO pinout inspector.
     - `notif_panel.py`: Per-sketch notification log viewer.
     - `settings_dialog.py`: Preferences modal (themes, CPU jobs, auto-save, baud reset).
     - `project_dialog.py`: Project selector & new project scaffolding wizard. Keep the Existing path blank at startup; selecting a source file preserves that file as the editor's active file, while folder validation stays at the project root. At compact widths shorten Recent/Open-window action labels but retain full accessible names.
     - `owner_ticket_dialog.py` / `owner_ticket_style.py`: Private developer tickets, login, connection status and local access settings; cached neobrutalist paper cards and responsive forms.
     - `modify_dialog.py`: Project sketch file management dialog (add, rename, delete).
     - `download_dialog.py`: Explicit handoff to the separate host bootstrap process.
     - `package_progress.py`: Window-owned, focus-preserving package job card with stage/progress display and a Notifications action.
     - `package_coverage.py`: Explicit asynchronous viewer for every board result with a virtual table, search/status filters and full reasons.
     - `theme.py`: QSS generator for Glass Smoked Dark, Glass Frosted Light and Solarized Dark.

   **Theme and log readability**
   - Developer tickets use their own neobrutalist NeoCard/PortalDialog surfaces and original SVG vectors. Exactly five completed left-clicks on the toolbar brand and a brief pause open the portal; local tickets remain available and cloud synchronization checks Firebase directly, independently of package Offline Mode. Count each completed click once, including double-click sequences. Use portal inks checked against solid paper and accent fills; retain the same appearance, keyboard focus, masked access keys, drafts and filters through workspace theme changes. Center the compact login card, scroll short forms and pin actions. Report failed local-access settings writes without dropping entered values. Keep Firebase provider configuration fixed. Run `direct/verify_owner_tickets.py` with a mocked service and network; verify that every developer screen is free of glass primitives and gradients. Only `--render-dir temp/...` writes captures. Never instantiate the live service during verification.
   - Build and serial output, ANSI foregrounds, connection state and transient status-bar messages use semantic colors with readable contrast against the active theme. Recolor retained output after theme changes instead of leaving stale inline colors.
   - Check rendered compatibility logs and notification cards against their actual reading surfaces. Share terminal ANSI colors between Windows and POSIX and enforce xterm minimumContrastRatio=4.5 for truecolor/indexed CLI text. Verify with `direct/verify_theme_readability.py` and `direct/verify_panel_readability.py`.
   - The workspace owns one theme signal connection and one propagation pass. Hosted panels opt out of direct theme subscriptions; standalone panels retain them. Status timers are window-owned, restart for the latest message and never clear a newer operation status. Failed notification clears preserve history; filters use bounded retained records and apply to live events. Refresh external history off the GUI thread on panel reveal, discard stale project results and preserve unpersisted live events. Report failed history writes without recursively persisting the warning. Notification replacement must be atomic; verify failure preservation with the isolated notification persistence/writes verifiers.
   - Keep Controls checkboxes at intrinsic width so Timestamps and Skip Compile remain a compact pair at wide sizes; let responsive reflow handle constrained widths.
   - The toolbars cannot be hidden, moved or floated (`MainWindow._pin_toolbars`, `createPopupMenu()` returns None). The title bar's only menu is **Flavour** (`_setup_flavour_menu`), filled from `backend.flavour_state()` each time it opens. Verify in `direct/verify_runtime.py`.
   - Keep keyboard focus on checkboxes visually confined to the indicator; do not draw a focus border around the full checkbox label.
   - Anchor the Workspace heading to the actions column, above Detach Editor or the compact Options button. Put spare width between the checkbox pair and actions; check heading alignment and complete action visibility through wide/compact transitions with `direct/verify_responsive.py`.
   - Keep palette and semantic contrast helpers in `main/core/theme.py` and `main/core/log_colors.py`. PyQt5/QScintilla sample processes must never import `main.qt`, whose signal bus loads PySide6. The read-only sample viewer inherits the saved content font and theme, colors every lexer style and fits the complete native frame in logical work-area units. Probe only prepared host interpreters off the GUI thread; preserve Ubuntu venv symlink spelling. Bound requests and reject already-queued superseded completions. Missing dependencies require Bootstrap; never install on a View Source click. Verify real sample copy/navigation, themes and scaling with `direct/verify_library_samples.py` in its own process.
   - Balance worker slots when thread construction/start fails, report failure through queued callbacks and release scan busy state without replay. Wire Catalog, Download and Update failure callbacks to their existing UI reset paths. A subsequent explicit click can retry. Verify resource failures and archive preservation with `direct/verify_browser_loading.py`.
   - Setup derives readable text inks with `src/modules/ui_palette.py` against solid native reading surfaces or static Qt glass/reflection bounds. Include selected log text and failed Solarized stages; preserve semantic hues and the shared palette. Keep this helper free of Qt imports so native fallback can paint before dependencies are available. Verify actual character formats and composited backgrounds with `direct/verify_bootstrap_headers.py`.

   **Startup readiness contract**
   - Construct the main workspace only after project selection. Do not prewarm hidden WebEngine views while the picker is open. Show the window before scheduling idempotent service startup; the editor loader handles its own readiness.
   - Keep hardware enumeration, root-source scans, parsing and metadata reconciliation off the GUI thread. Use cached ports in controls and populate them through the monitor worker. Defer catalog discovery until initial painting settles; never scan USB package trees at module import.
   - Every Windows start opens Bootstrap's window (the user's rule): it logs the GitHub update check and any update install, then runs and logs every installation check before the workspace opens. There is no warm-launch shortcut. Only a start while a workspace runs skips the checks: `_try_running_instance_launch` opens another workspace when the required paths exist and falls back to the checks if that child exits at once. Never replay hardware writes or CLI commands.
   - Slow storage is independent of CPU speed. `main/core/storage_resources.py` queues read-only host volume/sysfs hints in one bounded worker with TTL caches; default callers never wait. Build/Bootstrap workers may wait at most 350 ms total and must pass the current project/tool-store paths. Known HDD/USB-removable paths cap jobs at two, network paths at one; unknown storage retains the CPU/RAM policy. Do not benchmark-write, relocate user data, or run WMI/shell probes during UI construction. Verify with `direct/verify_storage_resources.py` and `direct/verify_storage_io.py` using isolated fixtures.
   - Startup of an already-attached MCU is passive: never set manual reset pending or pulse DTR/RTS on initial connection. Reset only from explicit reset controls or the upload flow.

   **Board selection and search contract**
   - Enable Compile when a board is selected. Serial Upload needs a selected port; a verified board's declared native USB/programmer interface can upload without COM. Unknown transports require a port. Describe the native interface in Upload's tooltip. Refresh directly from selection signals and operation completion; keyboard shortcuts recheck the same rules after asynchronous save. Keep exact target/framework validation in the backend pipeline.
   - Compile/Upload must repair unresolved cached Arduino rows in their request worker before target validation. Match installed definitions from the same app-owned store used for builds; disregard an unrelated inherited core directory. Normalize the Arduino build-define prefix and only the manifest's declared vendor prefix when comparing names. Preserve ambiguity rejection and framework constraints. Runtime never queries online registries; missing definitions require bootstrap preparation. Refresh must replace stale empty-ID rows under their existing display names, not retain them or add duplicate aliases.
   - Diagnose identity ambiguity separately from missing packages using the same matching scores and margin. Retain bounded competing definitions in published/cache rows; Compile/Upload must name the exact-model choice and must not prescribe repair as a way to choose between boards. Generic ESP32S3/C3 Arduino declarations are not automatically equivalent to a concrete DevKit or its memory configuration. Read every build define in compound and nested flags, both Arduino USB-property layouts, and exclude hidden discovery-only declarations. Cache schema 6 invalidates older parsed identities. Verify all parser cases with `direct/verify_board_declarations.py` and actual Compile/Upload ambiguity with `direct/verify_target_resolution.py`.
   - Board picking uses the published catalog without starting a registry refresh on every open. Refresh boards is explicit. Build the immutable metadata index and search it in one background worker with one latest pending request, queued Qt completion and stale-generation rejection. Debounce typing briefly; Enter waits for the current query. Virtualize rows with QListView, bound index/query caches, preserve category filters, recents and keyboard navigation, and stop/disconnect closed pickers. The footer contains only the count, Cancel and Select Board; do not add a Framework label or dropdown. On confirmation preserve a valid saved framework, otherwise choose Arduino or the sole available native framework. Exclude unavailable frameworks and leave multiple native choices unresolved without an explicit saved `board_frameworks` preference.
   - During local discovery, compute Arduino/PlatformIO identity, token and define evidence once per refresh and reuse only that pass's candidate string-matching state. Keep framework/MCU exclusions and deterministic tie ordering. For generic ESP32S3/C3 Arduino identities, strong variant/build evidence may select a distinct top PlatformIO candidate even with a small score lead; exact ties stay ambiguous. Other/name-only matches need the normal score margin. Rebuild evidence after metadata changes; never persist or share mutable matchers between refresh workers. Verify batch identity changes and ambiguity with `direct/verify_target_resolution.py`.
   - Publish incremental preview batches before expensive matching, but let only the completed catalog become authoritative. Enumerate manifest directories once per refresh, reuse bounded parsed records only after current-file validation, and make equal catalogs/revisions no-ops. Explicit user Refresh sets `invalidate_parsed=True` to reread current bytes even when metadata is reused; startup/automatic refresh stays warm. Use real stat identity when Windows DirEntry omits file IDs. Keep aliases, stale readers and concurrent cache publication safe; firmware checks still re-read source/manifest bytes. Verify with `direct/verify_catalog_io.py`.
   - Verify board gating with `direct/verify_controls.py` and search/ranking, responsiveness and lifecycle with hardware-free `direct/verify_board_search.py`. Its optional benchmark compares this checkout's HEAD search class using isolated fixtures; captures/reports go in `temp/`.
   - `direct/verify_target_resolution.py` verifies stale catalog repair through the actual Compile/Upload entry points. On Windows its optional `--compile-installed-esp32` copies installed packages into `temp/` and checks the real Compile button, Arduino conversion and firmware build. Mock persistence/hardware, keep all build outputs in the fixture, and never upload or run setup against the live store. Allow about 1.2 GB scratch space for the isolated package copies.
   - Preserve manifest `upload.protocol`, `upload.require_upload_port` and `upload.speed` through discovery, resolution and refresh. Use bootloader defaults for non-ESP targets; show their speed or Auto with the control disabled. Re-read transport metadata after bootstrap preparation and never pass a serial argument to a native programmer. Uninstalled/unverified transports use the generic PIO worker; only installed Arduino serial targets use optimized family paths. Abort serial uploads if the port changes during compilation. ESP connection retries are allowed only before erase/write starts; after a flash write begins, never replay it or pulse reset on failure. Keep the partial-write diagnostic visible and let the user retry after stabilizing the board/port.
   - All downloads/installations belong to bootstrap. `offline_bootstrap.py` prepares `direct/offline-packages.json`: all configured platforms, every declared board/framework package variant (including optional uploader/debug tools), builder preparation and configured sketch libraries. Verify transitive package dependencies, respecting framework-bundled libraries; missing dependencies must not become a success certificate after a PlatformIO warning. Both host setup paths run this before launch. Record readiness only after complete success; validate host, architecture, plan and local package files. Custom libraries/platforms belong in the plan. The default plan's `libraries` list is empty on purpose (the owner removed Servo, ESP32Servo and ArduinoJson); don't add default libraries back, since ArduinoOTA ships with the ESP cores and sketches add others from Resources. Never fabricate PlatformIO package metadata or defer installation to Compile/Upload/Reset.
   - The default plan prepares AVR, ESP32 and ESP8266 with Arduino. NodeMCU 0.9 and 1.0 must resolve independently to their exact definitions; downloaded Arduino archives alone never prove PlatformIO readiness. An explicit nonempty `frameworks` list selects declared frameworks for preparation; omission preserves complete framework coverage for configured platforms. Certify only the actual plan and explain that other installed targets may need an expanded plan. Preserve optional uploader/debug tools and unmatched package variants; exclude framework-specific packages only with manifest/configuration evidence. Never reduce coverage silently to shorten setup.
   - Before publishing Bootstrap success, audit every visible Arduino declaration from discovered/requested source roots in the separate preparation worker. Bind Ready to current parsed source bytes, original board-manifest receipts and the actual prepared plan, or an existing verified Arduino CLI certificate. Persist the complete `.mcu-bootstrap-board-coverage.json` atomically in the host package store and require it in the readiness certificate. Log ready/ambiguous/unavailable/outside-plan totals without claiming all Arduino names are prepared. Keep source scans and byte verification off startup/GUI threads; inject isolated source roots for `direct/verify_bootstrap_board_coverage.py` and offline preparation fixtures.
   - PlatformIO is the default compiler for every board it has exactly; a board it lacks builds with its own core through Arduino CLI. Downloaded metadata cannot grant readiness: only a compile with the exact installed core does. A compatible PlatformIO target takes precedence, and genuinely tied matches stay ambiguous until the board's own core is prepared, which then builds it. For generic ESP32S3/C3 identities, allow strong variant/build evidence to choose a distinct top PIO match even when the score lead is small; Never switch compilers after a PIO build failure. Keep exact source receipts/core/tool checks for retained CLI targets. Never infer metadata from folder names or silently replace a physical model. Verify with `direct/verify_bootstrap_arduino_sources.py`, `direct/verify_arduino_source_targets.py` and `direct/verify_target_resolution.py`. On Windows, keep the short app path for launch/config placement but write canonical physical paths for Arduino CLI's `data`, `downloads` and `user` directories so its hardware scanner can read packages through the junction alias. Ubuntu Bootstrap prepares or verifies the native Arduino CLI, and runtime discovery checks certified `.ubuntu-tools/` before PATH; report missing tools with the Ubuntu repair command.
   - Preparation certificates record board-definition byte hashes. Verify selected definitions in the separate preparation worker before reusing a certificate or reporting Ready; older certificates or changed bytes require explicit preparation. Keep this byte validation off the GUI/startup thread, preserve short package-store aliases and never weaken Compile/Upload source validation.
   - Isolate primary Arduino stores by exact core/version/index identity and host-native package store; preparing another source version must not replace a ready target or borrow the other host's resources. Search all existing verified receipts before adopting legacy folders and accept receipt identity after folder renames. Carry source-byte-bound preparation failure reasons into full coverage, revoke previous success before a mutating coverage refresh, and synchronize final downloader associations with aggregate coverage/readiness.
   - Preserve an original Arduino namespace across missing/corrupt certificates, failed repair and declaration changes. Retain unverified preparation intent independently from Ready certificates. Require current byte proofs to compile, and allow a backend change through an explicit verified PlatformIO association or a current unique compatible PlatformIO manifest match. Keep every equal-name source/version visible under stable distinct labels. Verify with `direct/verify_arduino_source_namespace.py`.
   - Arduino CLI builds consume both downloader libraries and the app-owned PlatformIO library collection using repeated collection flags. Keep input discovery and byte checks in build workers. Bind reused firmware to the current library search roots, library metadata, used source trees and compiler dependency bytes; force a clean compile when inputs change. Include the Arduino input helper in launch guards. Verify with `direct/verify_arduino_library_inputs.py`, including coarse-timestamp mutations and the upload write boundary.
   - Explicit board downloads hand off to `src/modules/board_preparation.py` in a separate private-runtime process after verified extraction. Retain default/previous coverage and pins. Arbitrary user-added indexes use exact installed/registered ID, name and hardware evidence with ambiguity rejection. Query a complete fresh registry in the private preparation child; the standard boards command can hide network failures and cannot establish absence. Optional user platform/version/HTTPS and board ID associations belong to requested index/package/architecture; remote documents cannot override them. Record actual source-to-installed-platform bindings, manifest hashes and exact requested builder receipts before Ready. Resolve every downloaded/index-listed board, retain failure reasons and write complete coverage under `logs/package-jobs/reports/`; partial packages still refresh ready definitions. File handoffs avoid command-line limits; bounded snapshots never truncate full reports.
   - Arduino CLI targets need their exact verified declaration proof. Ordinary PlatformIO compile/upload failures never switch the compiler. `arduino_cli_support.py` prepares exact core/version/FQBN targets in the exclusive online worker and certifies local core/tools. Independent compile probes run concurrently within the shared CPU, RAM and storage worker budget; compiler jobs are divided across concurrent targets to avoid oversubscription. Parse supported `core list` JSON layouts (`installed_version`, legacy version fields, or one explicitly installed release) while requiring the exact installed version; never interpret a boolean `installed` flag as a version. `arduino_backend.py` uses root sources and prepared inputs offline, rechecks receipts/current source/firmware before one upload attempt, and announces the chosen target. A newly installed compatible PlatformIO identity takes over. The sketch's Flavour options reach the FQBN. Keep source-bound alias proofs in app-owned package storage, revalidate in workers and show backend plus exact target in coverage. Verify with `direct/verify_board_index_targets.py` and `direct/verify_arduino_fallback.py`, using mocked registry/install/hardware calls only.
   - Hash the exact raw Arduino declaration bytes parsed into records, retain that receipt through catalog/cache/worker publication, and refuse missing or stale parsed receipts when applying prepared targets. Publication must compare current source and manifest bytes with their original verified receipts and downgrade changed rows before counting Ready. CLI builds bind staged copies to the captured root-source hash, then recheck Stop, board and port after expensive final preflight. Cache schema 6 rebuilds earlier Arduino identities. Verify source mutation, cache migration and malformed metadata with isolated catalog/index/fallback fixtures.
   - Native Windows PlatformIO processes and in-process setup managers use `platformio_locks.package_locks()` for the configured app-owned core. Open with O_RDWR|O_CREAT without truncating; release the byte lock while retaining a stable path, including finalizers, so parallel builders do not race deletion. Retry only native nonblocking EACCES contention; propagate unexpected lock errors immediately after closing the handle. Do not delete a held lock, alter ACLs or turn genuine access failures into retries/success. Keep Ubuntu native behavior and physical containment through aliases. Verify hidden/read-only files and real concurrent children in `direct/verify_platformio_locks.py`.
   - Windows setup ignores inherited PlatformIO cores outside this installation, matching workspace ownership; never create or modify a foreign inherited store. Ubuntu Bootstrap verifies an installed native Arduino CLI or prepares a pinned executable in `.ubuntu-tools/`; runtime discovery reads that certified location before PATH. Missing-tool guidance directs Ubuntu users to Bootstrap repair while preserving Windows guidance.
   - `src/modules/package_jobs.py` owns cross-process package-store coordination. Build/upload/reset workers hold shared use leases; background preparation reserves an exclusive waiting writer before mutating packages, blocking later readers while active users finish. Windows host repair guards initial store/configuration work and its complete seed/SCons/board-folder/offline preparation stage through `_bootstrap_tool_store_lease`; Ubuntu guards the native offline preparation child. Release host repair leases on failure/return and before workspace launch. Python environment repair remains a separate setup concern. Queue and disk failures must terminate truthfully, cancellation releases reservations, and dead-worker leases are reclaimable. Keep waiting/acquisition and job I/O off the GUI thread, preserve short Windows core aliases, and never replay a hardware operation after lease failure.
   - Publish atomic bounded live job snapshots with job identity, monotonic sequence and retained stage transitions. Coalesce percentages without losing diagnostics or final outcomes; independent workspace readers reject stale events and report interrupted processes once. Retain the newest 48 completed/interrupted jobs and their associated request/report files; active jobs are never pruned. `main/core/package_activity.py` forwards progress through queued Qt signals. The `PackageProgressCard` stays parented inside the main window's bottom-right corner, preserves typing focus and theme changes, and hides independently of the job. Notifications retain stage/final history, while completed ready subsets trigger local catalog refresh. **View all board results** opens `PackageCoverageDialog` only on an explicit details action; load reports and filter immutable rows off Qt, reject stale/closed completions and validate report identity/containment/limits. Preserve full reason text and report every included board. Verification must route events/leases through `MCU_PACKAGE_EVENTS_ROOT` or explicit fixture roots under `temp/`, never live logs or caches.
   - `offline_runtime.py` and `offline_platformio.py` keep package installation in Bootstrap in both modes, including nested Python builders. Offline Mode is limited to board/library preparation: it never blocks DNS, sockets, Cloud, Developer Access or user connections. Installed/local symlink packages remain usable. Bootstrap installs a conditional `.pth` installation guard; the root comes from the launch environment so moves stay supported. Main entry points check mode-specific readiness before opening the workspace. Setup and user-terminal handoffs remove inherited runtime/no-index variables. Runtime board refresh reads local manifests/catalog snapshots; the Bootstrap toolbar action opens a separate setup process and rechecks busy state. Keep Monaco/xterm/assistant assets local and remove pip/CDN fallbacks.
   - The real project build verifies source compatibility with the declared framework. A single declared native framework can be selected automatically; multiple native frameworks stay explicit. Require Arduino for .ino sources. Cache identity reflects current framework/definition on every call, across windows; recognize BIN/HEX/UF2/ELF outputs. Use `direct/verify_offline.py` for isolated package planning, startup certificates, setup handoffs, app-network/loopback availability and actual PlatformIO missing-package rejection. Mock all bootstrap installers/builders; never run live setup during verification.
   - Use `direct/verify_board_families.py` for isolated multi-family framework/transport checks and native Upload-button clicks. Optional `direct/verify_target_resolution.py --compile-installed-avr` builds Uno, Nano ATmega328 and Mega 2560 through the actual Compile button with copied installed host-native packages. Ubuntu accepts an explicit read-only `--avr-core` store and refuses copied Windows stores. No verifier runs installs, uploads, or live persistence. A native Ubuntu run provisions AVR packages separately in `temp/` before running this probe.
   - `direct/verify_platforms.py` checks host/import order, native environment replacement, guarded runtime discovery, mocked venv setup/argument forwarding, POSIX upload sessions and Bash/Windows Script Host syntax. Syntax checks never execute installers or launchers; Windows Script Host skips on Linux. Report native Ubuntu results separately from Windows simulations.

   **Project selection and cancellation contract**
   - Backend startup has no bound sketch until explicit project selection or a supplied project path. Never create or default to `Documents/example`, or bind a remembered folder before the picker. Keep AI review/watchers unbound, initial project paths empty and caches untouched until selection. The picker defaults to `QStandardPaths.DocumentsLocation` with `Path.home()/Documents` as its empty-location fallback; explicit initial/workspace selections remain valid. Verify absent and existing examples, remembered paths and redirected Documents with isolated `direct/verify_projects.py` fixtures on both hosts.
   - Windows foreground retries belong to the selector, stop on hide and skip a different active modal widget. Never re-show a dismissed native handle or focus over a project/dirty-buffer prompt; verify cancellation and nested prompts in `direct/verify_projects.py`.
   - Project selection uses cached static glass cards/header in every palette, four compact tabs, smoked reading surfaces, pinned actions and scrolling/reflow on short screens. Destination and dirty-buffer prompts retain native semantics over the same glass. Verify physical monitor-frame fit and padded text-line heights at 100–200%; preserve selection/input/focus through theme and sizing changes. No idle blur/animation loop.
   - Existing project Browse starts at `QStandardPaths.DocumentsLocation` on every click, with `Path.home()/Documents` only as an empty-location fallback. Do not reuse the active sketch, edited path or last native-dialog folder as its start. Preserve chosen-path previews and cancellation; the New Project location picker keeps its own behavior. Verify startup/workspace, redirected Documents and repeated clicks with isolated `direct/verify_projects.py` fixtures.
   - Existing-project previews list the shallow root files and highlight the `.ino` that owns `setup()` and `loop()`; show split ownership by filename. Use a thin, theme-colored rail to link markers for the MAIN sketch, entry-point contributors and supporting files only when multiple files are listed. Keep empty and single-file previews compact at the top, directly beneath the path field, with spare height below. Let multi-file lists fill the available preview space, serve as the normal project summary, and reserve supplemental text for errors and scan warnings. Keep directory enumeration and source reads on a bounded worker, discard stale results after path changes, and preserve the selected file as the initial editor tab. Verify empty, single-file and multi-file states, markers, list sizing and warning visibility with `direct/verify_projects.py`; capture only under `temp/`.
   - Existing-project opening accepts only a selected sketch root with a non-empty top-level `.ino`, `.cpp`, or `.c` source. Reject the Documents root and folders without such a source before window-choice or dirty-buffer prompts, ownership claims, history, metadata, cache, or child-window launch. Never scaffold an existing folder; only New Project creates starter sources. Keep the probe shallow and bounded for network/removable storage, and verify current-window and new-window rejection with `direct/verify_projects.py`.
   - Right-clicking the project title or icon opens the native picker; Cancel must safely close the dialog and leave the editor and monitor responsive. Project selector cancellation must be idempotent.
   - Workspace Project / Ctrl+O asks whether each selected or created project should use the current window or an independent private-runtime process while idle. The Existing path begins blank; selecting an `.ino` preserves that file as the editor's initial tab. During any active operation (compile, upload, clean, reset, or another action), disable project-selector entry points and reject project creation, opening, switching or focusing in the backend, including requests targeting a new window. Re-enable the controls after the operation ends. When idle, opening in a new window preserves the current editor, terminal and target state. Switching the current window asks to save, discard or cancel when editor buffers are dirty; await the Monaco WebChannel save acknowledgement before switching. Startup selection opens the first project directly. Arduino compile logs identify the root `.ino` that defines each of `setup()` and `loop()` and flag missing or duplicate definitions.
   - The picker's Open projects tab lists live registered windows with full folder paths. Reopening a sketch focuses its existing window. Windows uses native foreground activation; Ubuntu uses a same-user local Qt activation endpoint. Never duplicate ownership of one project or serial port.
   - `config_store.py` serializes preference transactions and merges changed snapshot keys across processes. Project/port claims must be atomic, handle failed persistence, and precede sketch writes or serial connection. A new project never overwrites an existing folder. Mock process spawning and metadata in verification.
   - Equal settings copies and generated metadata must not replace files or update timestamps. Preserve authoritative per-user save failures, portable-copy repair and fresh transactional merging. Last-used fonts/display checkboxes are shared; hardware ownership remains per-instance. Keep failed-save rollback visible. Preserve editor focus through theme/detach changes and recover only unexpected blank mouse cursors; never override ordinary resize, wait, link or text cursors.
   - Persist instance settings and shared theme changes in one transaction; report failure and keep the active theme unchanged. After a confirmed project switch, prune only snapshots from discarded projects; retain current-project dirty buffers and recovery through theme changes, resize and detach/reattach.
   - Give live notification events unique IDs shared with persisted records so asynchronous history refresh cannot erase an unpersisted event or duplicate a saved one. Settings may carry full `history_message` text separately from the short status message.

2. **Monaco Editor Frontend (`src/editor/index.html` + `bundle.js` + `qwebchannel.js`)**
   - Embedded offline via `QWebEngineView` and `QWebChannel` (`src/editor/qwebchannel.js`).
   - Self-contained HTML page backed by local offline Monaco `bundle.js` (no CDN dependencies).
   - Python-to-JavaScript bridge exposes `EditorApi` via Qt WebChannel.
   - **Source tabs** use static glass borders, file icons, dirty dots, full-path tooltips, drag ordering and keyboard navigation (arrows/Home/End/Enter/Space). Preserve the offline bundle's models. `role=tab`, roving focus and `aria-selected` must follow the active model.
   - **Ctrl+Click / F12 Go-To-Definition** with cross-file symbol resolution (`findProjectSymbol()`, `parseSymbolDetails()`), including built-in Arduino function registry (`BUILTIN_ARDUINO`).
   - **Ctrl+Hover** floating definition card with function signature, parameters, and return type.
   - **No live syntax checking**: compiling is the only code check; errors appear in the Build Console.
   - **AI Edit Highlights** — Bounded line diff with static Monaco decorations:
     - 🟢 Green added/replacement AFTER text and addition gutter markers.
     - 🔴 Red removed-original markers with bounded read-only previews; pure deletions do not tint surviving text.
     - Preserve line count summaries, review controls, model/undo state and highlight dismissal.

3. **Dedicated AI Assistant Controller (Windows: `src/modules/dedicated_AI.py` & `main/qt/ai_panel.py`; Ubuntu: `main/qt/posix_ai_panel.py`)**
   - Shows the agent list, then runs the chosen agent's terminal session inside a right-side collapsible panel.
   - Can be toggled visible/hidden dynamically via the AI Assistant toolbar button or the header's Hide button.
   - `AIController` manages session lifecycle and a file-watcher for AI-applied edits.
   - When AI edits a file, `AIController` reconciles editor state, static green/red review highlights and a notification entry under existing revision/Accept/Reject authority.
   - Ubuntu keeps a single protected assistant PTY, retains it through hide/reveal and starts only empty PTYs during bounded recovery. `main/platforms/ubuntu_opencode.py` owns native OpenCode discovery and the restart limit; general Bash sessions remain in the Terminal tab.

4. **Project Terminal (`src/modules/project_terminal.py` & `main/qt/terminal_panel.py`)**
   - Full-featured integrated terminal using `pywinpty` + `xterm.js` (ConPTY backend).
   - Supports **PowerShell (`pwsh`)** and **Command Prompt (`cmd`)** sessions with dynamic multi-terminal tabs.
   - Terminal opens with zero tabs. Windows show/reveal/refresh/project changes must not start an engine or shell; only explicit PowerShell/CMD choices create sessions. While empty the header shows its title with **New PowerShell** and **New CMD**; beside open tabs a compact single `+` with an InstantPopup chooser and no split arrow replaces them. The empty message keeps its whole width (no alignment flag) and shortens on short panes. Hide the empty tab bar and cap short-strip minimum width to its intrinsic hint so Qt's scroll-button reservation cannot leave a gap after a short tab; retain normal scrolling for many sessions. Reset inherited tab margins/selected borders to fit the header. Ubuntu starts empty until New Bash; keep the explicitly opened OpenCode assistant behavior separate. Preserve sessions through passive hide/reveal, gate delayed native resize/focus against current visibility/readiness/session state, and keep idle theme/font choices without pending IPC. Resize through the workspace splitter, without a terminal Full/Restore toggle. Verify lifecycle with `direct/verify_terminal_startup.py` and `direct/verify_posix_terminal_state.py`, and actual painted tab-to-button geometry across themes/scales with `direct/verify_responsive.py`, mocking all child startup and controls.
   - Switching and spawning shells maintains individual session state, scrollback, and prompt rendering.
   - Clear removes display/history only; never type `Clear-Host` or `cls` into an active CLI. End session terminates the selected PTY.
   - Runs as a child process to avoid UI thread contention.
   - Terminal server shutdown must call server_close after shutdown to release its HTTP listener. Verify the real worker stops and the socket is closed with direct/verify_terminal.py, including Python warnings enabled; finalizer warnings can occur even when a process exits successfully.
   - Pass xterm capability replies, Unicode, alternate screens and bracketed paste intact. Acknowledge output after parsing; bound outstanding output and history. Preserve the user's CLI PATH and remove Python host environment overrides from shell environments.
   - Coalesce resize/font/theme controls in the Qt panel's bounded worker queue. Only explicit user actions create or restart shells; never replay commands after failure.
   - Build/serial displays bound both pending entries and characters before crossing Qt's event queue. Limit render batches and document/history sizes, including streams without newlines. Show truncation/backlog notices; Clear and ANSI clear must clear retained display history too.
   - Serial input uses `main/core/serial_stream.py` for incremental UTF-8, split CRLF and visible invalid-byte/control escapes. Never pass raw NUL to Qt/clipboard or replace invalid bytes silently. Deliver newline-free prompts in bounded coalesced chunks; finalize already read data and incomplete controls on disconnect/stop. Preserve passive DTR/RTS and never infer a baud from garbage or switch/reset automatically. Open each serial session as explicit 8N1 with all flow control disabled, freeze its port/baud identity before opening and report that exact identity back to the picker; discard stale input buffered before the new session becomes live. Non-UTF-8 input gets one explanatory notification per connection, outside the device text. Use one bounded notice worker (one active and latest pending) so history storage cannot stop UART reception. Reader log locks cover memory only; Copy/Clear never wait on port opening/closing or notification writes. Rebuild bounded visual paragraphs before Qt insertion while retaining full bounded copy history. Clipboard retries reuse one snapshot, have a strict attempt limit and cannot overwrite a newer copy.
   - Serial Pause freezes painting while retaining bounded incoming history. Header Copy flushes one retained signal-bus snapshot and includes pending view history; selection copy preserves visible selection. Keep firmware-authored timestamp prefixes; add application timestamps once per logical line. Fragmented ANSI parsing must bound pending controls and expose incomplete tails on EOF/Copy; only explicit erase-screen commands clear history. Clear purges reader coalescing and both queues without resetting the byte decoder, connection or device. Reject late reader generations while preserving already accepted history. Verify with `direct/verify_serial_reader.py`, `direct/verify_serial_view.py`, `direct/verify_serial_delivery.py` and the existing runtime/performance verifiers using mocked persistence/hardware.
   - Bound every live serial paragraph before Qt insertion, including long closed lines followed by ordinary messages in the same batch. Keep short-record insertion fast, cache semantic QTextCharFormat values until theme changes, and keep a stable 8191-unit newest tail once a visual line is shortened. Preserve surrogate pairs, the original application timestamp and one visible truncation marker; Copy retains the received journal. Apply the same bounds during Resume/theme rebuilds. Instrument actual insertion in isolated fixtures, not only the final document size. An old reader's cached Clear callback must recheck its generation. Teardown close errors must never mask the original port-open/read failure or prevent disconnected status/recovery scheduling.
   - Preserve the original Build Console journal: section dividers, worker banner, each compiling filename and boxed timing breakdown. Do not replace compilation files with a count/latest-file summary or hide dividers behind another view. Use the same saved monospace point size for headings, frames and values to keep columns aligned. Header Copy includes retained events hidden by warning filters; selection copy uses visible selected text. Respect timestamps and move clear-on-action preferences into Options on narrow headers.
   - Build delivery queues evict ordinary chatter before diagnostics while keeping both character/entry bounds and visible omission notices. Coalesce only valid adjacent declared progress patterns, never compilation file events; preserve diagnostic barriers, cache semantic formats and update retained sizes incrementally. Use one bounded history, expiring FIFO. Drain PlatformIO build output and both optimized/native upload paths through a bounded reader queue so quiet dependency scans or bootloader handoffs can emit truthful silence updates and Stop can reach a cancellable process without waiting for another line. Native upload Stop stays available during scans and connection, then disables on the first erase/write indication; a failed write is never replayed or followed by an automatic reset. Share the upload scan-noise classifier across Windows and Ubuntu while preserving diagnostics, programmer output and PlatformIO outcomes. Do not claim a fixed SCons duration. Strip fragmented terminal controls with `main/core/console_text.py`; Clear resets pending escape state and history. Never replay build or upload operations.
   - Recognize PlatformIO status/banner records conservatively in `web_bridge.py`; suppress only exact routine boilerplate outside diagnostic context. Preserve every compiler file, compiler notes, source/carets, unknown custom-builder output and SCons failures. Test parser routing without importing the backend or executing builds using `direct/verify_build_log_routing.py`, Qt rendering/copy/follow with `direct/verify_build_console.py`, and queue/resource limits with `direct/verify_performance.py`.
   - Scope ESP connection and BOOT-hint rows to `_op_session_id` with explicit `progress_key` values. Finalize pending polling on every failure, exception and Stop; use compact terminal labels without a live bar. Keyed rows may update across intervening output, but completed diagnostics and generic regex barriers remain immutable. Preserve esptool's wrong-chip detail, show detected/selected chips and the matching-board action, omit upload-speed advice and never retry a confirmed target mismatch. Verify display/copy/theme/clear behavior with `direct/verify_build_console.py` and mocked child/status paths with `direct/verify_upload_workers.py`.
   - Send dirty state and the current recovery snapshot together for every edit (`update_editor_buffer`); do not debounce recovery text, and keep no editor polling timer once Monaco's listeners are installed. Verify with `node direct/verify_editor_resources.js` and the recovery lifecycle in `direct/verify_performance.py`.
   - External edit scans and settled review-journal writes run in one background worker, with coalesced filesystem wakeups and stale-project/manual-save rejection; Qt watcher/timer updates return through queued completion. Hardware-state persistence similarly serializes one active and one latest pending payload. Do not use a timestamp-only source cache at build/upload boundaries or restore copied source timestamps that can hide a changed same-size file from compiler deciders. On a changed staged-file timestamp collision, advance only that generated copy or fail rather than silently accepting stale objects. Verify with `direct/verify_slow_storage_flow.py`.

5. **Runtime Guards & Crash Detection**
   - **`src/modules/private_python_guard.py`**: Windows private runtime / native Linux virtual-environment guard.
   - **`src/modules/platform_runtime.py`**: Host identification, native paths/locks and CPU startup guard. Fewer than four physical cores stops launch; use logical threads only when topology is unavailable. Unknown logical counts fail with a notice.
   - **`src/modules/runtime_resources.py`**: Shared budgets for 4/6 physical cores, at most 6 logical threads or low RAM. Disable editor animation/minimap and reduce terminal history. Reserve two logical threads for the interface; `main/core/build_resources.py` also caps compiler jobs at 2 on four physical cores and 4 on six, including 8/12-thread SMT CPUs. RAM/storage limits can reduce these further. Clamp saved compiler jobs to these budgets; favor responsiveness over maximum throughput.
   - **`src/modules/recovery.py`**: Bounded retry budgets for transient readers/renderers. Preserve dirty buffers and reject stale serial generations. Errors remain visible. Never retry flashing, erasing, resets or shell commands automatically.
   - **`src/modules/crash_detector.py`**: Session sentinel, unhandled exception recorder, and startup crash recovery marker engine.

6. **Launchers & Native Wrappers**
   - `src/modules/launcher.py`: Python entry point for initializing configuration and launching the main GUI.
   - `src/launcher.cpp`: Native C++ executable wrapper that initializes environment variables and launches silently on Windows without popping a console window.
   - `src/launcher.cs`: C# launcher source (compiles to `MCU_Flasher.exe`).
   - `direct/windows/run.vbs`: Windows bootstrap launcher that normally uses the current user token, hides the console, and requests targeted UAC only for the USB drivers, once per installer. The old VBS path forwards here; preserve ASCII/CRLF for Windows Script Host. Refreshing `src\_python` retries moving the old copy for about 12 s (an SMB share can hold it briefly) and then shows "Runtime Busy", not "Runtime Missing"; a drive-root `scriptDir` such as `N:\` loses its trailing backslash.
   - `direct/ubuntu/setup.py` and `run.sh`: Native venv setup/launch with no system pip writes; `run.sh --repair` explicitly repairs dependencies. Preserve LF shell line endings, project paths with spaces, and `--new-window` forwarding.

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
│   ├── windows/run.vbs             # Windows bootstrap with early CPU guard
│   ├── ubuntu/run.sh               # Native Linux private-venv launcher
│   ├── ubuntu/setup.py             # Repairable Linux dependency setup
│   ├── ubuntu/requirements.txt     # Native Linux dependencies
│   ├── runThisOnWindows.vbs         # Compatibility forwarder
│   ├── runThisOnUbuntu.sh           # Compatibility forwarder
│   ├── setup_ubuntu.py              # Compatibility forwarder
│   ├── verify_platforms.py          # Isolated host and launcher contracts
│   ├── verify_runtime.py            # Hardware-free runtime and real Qt checks
│   └── verify_terminal.py           # Windows ConPTY/xterm protocol verification
│
├── main/                             # Native PySide6 (Qt) Desktop UI & Backend Engine
│   ├── __init__.py                  # Public exports (MCUWebBackendAPI, main)
│   ├── mcu_flash_gui.py             # Desktop launcher, core checks & Qt application bootstrapper
│   ├── web_bridge.py                # Asynchronous backend controller & toolchain bridge
│   │
│   ├── platforms/                   # Separate Windows and Ubuntu host implementations
│   │   ├── windows.py              # Bootstrap, aliases and Windows executables
│   │   └── ubuntu.py               # Native packages, paths and POSIX process sessions
│   │
│   ├── qt/                          # Native PySide6 Desktop UI Panels
│   │   ├── main_window.py           # MCUMainWindow root window with dock splitters
│   │   ├── toolbar.py               # Action controls, board/port dropdowns, baud selector
│   │   ├── editor_panel.py          # Monaco Editor panel (QWebEngineView + QWebChannel)
│   │   ├── console_panel.py         # Colorized build and upload console output
│   │   ├── serial_panel.py          # Live serial monitor with baud control & send bar
│   │   ├── terminal_panel.py        # Embedded multi-session terminal panel (pwsh/cmd tabs)
│   │   ├── posix_terminal_panel.py  # Native Linux multi-session Bash PTYs
│   │   ├── posix_ai_panel.py        # Native Linux protected OpenCode assistant PTY
│   │   ├── assistant_loader.py      # Loading screen covering the assistant until it has painted
│   │   ├── glass.py                 # The scene behind glass surfaces, frosted sheets, and focused tool tabs
│   │   ├── taskbar.py               # Windows taskbar icon and identity for top-level windows
│   │   ├── interface_size.py        # Per-monitor interface scale, chosen or automatic
│   │   ├── icons.py                 # Theme-aware vector icons
│   │   ├── ai_panel.py              # Collapsible OpenCode AI assistant panel
│   │   ├── compat_panel.py          # Compatible boards viewer
│   │   ├── notif_panel.py           # Per-project notification viewer
│   │   ├── detached_editor.py       # Independent popped-out editor window wrapper
│   │   ├── settings_dialog.py       # Application preferences modal
│   │   ├── project_dialog.py        # Project selector & new project scaffolding wizard
│   │   ├── modify_dialog.py         # Project sketch file management dialog
│   │   ├── download_dialog.py       # Separate bootstrap handoff
│   │   ├── theme.py                 # Precision dark/light QSS stylesheet engine
│   │   └── signals.py               # Centralized QtSignalBus for thread-safe event routing
│   │
│   └── core/                        # Core Foundations & System Services
│       ├── constants.py             # Global constants, regexes, baud rates & telemetry
│       ├── theme.py                 # Theme class, color tokens & styling engine
│       ├── config.py                # Settings persistence, multi-instance PID locks
│       ├── file_utils.py            # Windows attributes (attrib +h), UNC paths, robust file I/O
│       ├── toolchain.py             # Stable host-selecting API
│       ├── build_resources.py       # Shared CPU/RAM/storage budgets
│       ├── board_catalog.py         # Installed/cached/registry board definitions and frameworks
│       ├── target_profile.py        # Exact target validation and upload transport requirements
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
│   │   ├── platform_runtime.py      # Host detection, native paths/locks and CPU guard
│   │   ├── runtime_resources.py     # Shared low-end CPU/RAM policy
│   │   ├── recovery.py              # Bounded transient retries, no command replay
│   │   ├── arduino_lib_req.py       # Glass Arduino library/board package browser
│   │   ├── detector.py              # USB serial port auto-detection & board probing
│   │   ├── downloader.py            # Resumable downloader with SHA-256 validation
│   │   ├── win_subprocess_hide.py   # Windows CREATE_NO_WINDOW subprocess suppressor
│   │   ├── reset_editor.py          # Historical settings tool; not Qt renderer recovery
│   │   ├── setup_ide_paths.py       # Dynamic compile_commands.json path re-navigator
│   │   └── get-platformio.py        # Bundled official PlatformIO installer script
│   │
│   ├── editor/                      # Offline Monaco Editor Web Assets
│   │   ├── index.html               # Monaco Editor host page with QWebChannel bridge
│   │   ├── terminal.html            # Native Linux xterm frontend and parsed-output ACKs
│   │   ├── bundle.js                # Offline Monaco Editor JS bundle (no CDN)
│   │   ├── project_files.js         # Incremental file add/rename/delete without resetting models
│   │   ├── assistant_readiness.js   # Decides from xterm's screen when the assistant has painted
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
│       ├── bootstrap_config.json    # Bootstrap update/skip config
│       ├── arduino_browser_settings.json # Board browser user preferences
│       ├── arduino_cli_path.txt     # Cached Arduino CLI binary path
│       ├── dbs_notif.json           # Global notification fallback store
│       ├── dbs_create.py            # Notification DB CRUD: create
│       ├── dbs_read.py              # Notification DB CRUD: read
│       ├── dbs_update.py            # Notification DB CRUD: update
│       └── dbs_delete.py            # Notification DB CRUD: delete
│
├── installers/                      # Offline Binaries, Toolchains & USB Drivers (Git LFS)
│   ├── CP210x/                      # Silicon Labs CP210x USB drivers
│   ├── CH34x/                       # WCH CH340 / CH341 USB serial drivers
│   ├── arduino-cli.msi              # Arduino CLI installer (when the per-account download fails; never winget)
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
- **Thread safety**: Workers emit `QtSignalBus` signals to GUI-thread slots. A contextless `QTimer.singleShot` called by a worker is not a substitute for a GUI-thread receiver.
- **Window ownership**: Parent toolbar labels and controls before showing them. Resizing from compact to wide must not expose independent windows. Keep board selection in Controls; no target-board banner.
- **Detached editor**: `DetachedEditorWindow` opens only through Detach Editor. Closing reattaches the existing `MonacoEditorPanel`. Use `takeCentralWidget()` before reparenting, preserve dirty buffers and restore the previous visibility choice.
- **Tabs**: `WorkspaceTabBar` retains native keyboard navigation and a focus ring separate from selection. Source tabs preserve model identity/order, dirty state and accessible focus. Use theme tokens and static glass surfaces; no compositor blur or perpetual animation.
- **Settings accuracy**: Reset and OS-following fallback use `_theme_rev["default"]`. The Qt workspace always hosts offline Monaco with automatic resource settings; do not offer an unused alternate editor engine or describe legacy `editor_mode` as an active control.
- **Critical Operation Protection**: `closeEvent` checks backend state (`is_busy`, `_current_op_phase`, `active_operation`). Destructive phases (`"flashing"`, `"writing"`, `"erasing"`, `"resetting"`, `"cleaning"`) or active toolchain downloads block exit with an explanatory warning. Pure compilation (`"compiling"`) is safely cancellable.

### 2. Modifying the Monaco Editor (`src/editor/index.html` + `qwebchannel.js`)
- Hosted inside `editor_panel.py` using `QWebEngineView`.
- Bidirectional Python ↔ JS bridge:
  - Python calls JS via `evaluate_js("functionName()")`.
  - JS calls Python via `window.pywebview.api.methodName()` (polyfilled through `QWebChannel`).
- Monaco decorations (`deltaDecorations`) are used for diff highlights and hover cards.
- **AI Edit Highlights**: Preserve bounded line-diff work and existing review authority. Added/replacement AFTER text is static green; removed originals use static red markers and bounded read-only previews. Keep `.ai-edit-added-line` / `.ai-edit-removed-line` free of recurring glow animation, preserve model/undo state, and verify actual rendering with `direct/verify_ai_diff_colors.py`.

### 3. Toolchain & Serial Monitor Execution Pipeline
- **PlatformIO targets**: Validate the exact board and declared framework through `target_profile.py`; never silently substitute a family default. `.ino` projects require Arduino. Runtime refresh reads only installed/cache definitions. Firmware cache fingerprints include host, board/framework/platform, manifests and sources.
- **Bootstrap-Only Board Toolchain Preparation**: Both modes prepare and certify the configured board/library plan before launch; additional targets use explicit board preparation. Offline Mode changes board/library preparation only; application networking stays available. Compile, Upload and Reset never call installers.
- **Process Scheduling Priority**: Background compiler subprocesses are launched with `BELOW_NORMAL_PRIORITY_CLASS` (`0x00004000`) on Windows, ensuring the Qt event loop, Monaco editor, and serial monitor remain responsive under full CPU load.
- **Operation Phase Scoping**:
  - `_active_operation == "compile"`: Serial Monitor, Reset DTR/RTS pulse, Baud Rate selection, and Send bar remain **fully functional and active**.
  - `_active_operation in ("upload", "flash", "reset")`: Flashing tools take exclusive ownership of the COM port; Serial Monitor is temporarily paused and auto-resumes once flashing completes.
- **Post-upload restart and tab parity**: The operation worker completes its declared restart and checks the result before success. Delayed GUI callbacks only focus Serial Monitor; they never pulse hardware. Errors stay visible in Build Console.
- **Reset on Baud Change**: Configurable preference (`reset_on_baud_change`) to toggle automatic DTR/RTS reset pulses when switching baud rates.

### Round of 2026-12-13 (monitors, logs, compile jobs, sketch switch, MicroPython stalls)
- Monitor options: `main/qt/monitor_options.py` `MonitorOptionsFooter` lays each row out
  as its own QHBoxLayout (never a shared grid, which squeezed "Serial on Success") and
  picks full labels, short labels, then wrapped rows. Build Console and Serial Monitor
  put it at their bottom-left; rows that do not fit a very short pane scroll, never hidden
  in a menu. Verify `verify_responsive.py --only monitor_options` and `verify_monitor_matrix.py`.
- Log icons: `main/qt/log_buffer.app_text` strips only leading pictographs from the
  app's own lines (U+2139 and the emoji ranges); board stream text and user literals
  mid-line stay. Production strings carry no "ℹ". Verify `verify_build_console.py`
  and `verify_svg_icons.py`.
- Compile jobs: `build_resources._resource_safe_worker_count` leaves two logical
  processors free (physical ≤ 2 keeps `physical*2-2`); Linux builds run at nice 5
  through `ubuntu.process_options(priority=True)`. Verify `verify_runtime.py`.
- Responsiveness: `main/qt/stall_watch.StallWatch` writes the main thread's stack to
  `gui-stall-<pid>.log` after 2 s and 10 s stalls; `WorkspaceTabBar.wheelEvent`
  ignores the wheel. Verify `verify_build_console.py`.
- Port list: `ControlsBar.on_ports_updated` re-opens an open popup with
  `maxVisibleItems >= count` so it grows (use getattr: verify_connection_loss runs the
  method on a plain combo). Verify `verify_performance.py` and `verify_connection_loss.py`.
- Sketch switch: `open_project` calls `_release_hardware_for_new_sketch` when the folder
  changes: no control-line change, `claim_serial_port("")`, `select_board("")`.
  Lite's worker calls the same method. Verify `verify_projects.py`.
- MicroPython stalls: `micropython_serial.upload` retries one file once over
  `_reopen` (Ctrl-D, close, `_raw_repl(port, 5)`) after a `TransportError` on USB only.
  Verify `verify_micropython.py` `test_a_stalled_first_transfer_is_written_again_over_a_new_link`.
- MicroPython on a CH343 over Windows' usbser.sys (December 16): an RTS change alone never reached the
  device, so after `--after no_reset` the board stayed in its bootloader and every REPL round failed.
  `monitor_connection.set_rts` sets DTR again to its own state after RTS (esptool's work-around); the ESP
  `_run_reset_waveform` and `PassiveTransport.hard_reset` use it, and `idle_after_reset` clears RTS
  before DTR. A board whose `_boot.py` could not mount its filesystem loops in `inisetup.fs_corrupted`
  (Ctrl-C still reaches the REPL); `upload` sees `statvfs('/')` report 0 and runs
  `_MOUNT_OR_MAKE_FILESYSTEM` (mount, else blank block 0 and `inisetup.setup()`). Verify
  `verify_micropython.py` `test_upload_makes_a_filesystem_the_board_could_not_mount`.

### 4. Remote / UNC Network Path Pipeline
- `is_unc_or_network_path()` detects UNC paths (`\\server\share`) and network drives.
- Read root sources through their original paths and stage them in a local build workspace.
- Reserve the shared temporary network drive for CMD tools that need a drive letter.
- `_remote_workspace_root()` routes build workspaces to local fast storage to avoid SMB `.sconsign*.dblite` locking errors.

### 5. Bootstrap & First-Run Pipeline (`src/modules/bootstrap.py`)
- Invalidate Python discovery caches after pip transactions and in the Ubuntu
  launcher after child setup, before rechecking prerequisites. A negative directory
  cache can survive installation on coarse-timestamp storage. Keep initial package
  checks bounded to three workers; preserve real dependency/architecture failures.
  Verify `direct/verify_bootstrap_cold_cache.py` and the Ubuntu launcher regression
  with isolated directories and mocked installation, including unchanged mtimes.
- Ubuntu cloud prerequisites include both the libsecret client and a Secret Service
  provider (`gnome-keyring`). Preserve strict vault errors for saved account credentials;
  do not replace a locked vault with empty settings or a successful fallback probe.
  Label endpoint reachability separately from sign-in/database access. HTTP
  401/403/405 can establish reachability, but redirects, 404, 429 and server failures
  cannot establish health. Keep account mutations non-replaying and credentials
  encrypted; retry account access on explicit Check connection after unlock.
- Windows release-first preparation uses the pinned archive size/SHA256 and `bootstrap_seed.py` to inspect genuine package metadata and usable manifests. Import only absent compatible package groups; preserve existing destinations, archives and failed checkpoints. Reinspect after importing platforms, then resolve missing packages normally before readiness. Do not fabricate `.piopm`, overlay installed directories, auto-prune incompatible SCons, or treat the release as a complete plan certificate. Native Ubuntu never imports the Windows seed. Verify with isolated `direct/verify_bootstrap_seed.py` fixtures.
- Read update versions from the same explicit interpreter used by pip, with fresh distribution metadata and PEP440 ordering. Reject conflicting metadata, verify actual installed versions after upgrades and keep the base runtime separate from the application venv. Never seed or sync individual missing package/metadata trees in either direction; use target pip for missing dependencies. An incomplete check must not report all utilities current. Use `direct/verify_bootstrap_updates.py` without installing packages.
- Serial output wraps to the viewport by default (`serial_line_wrap`), with a saved Wrap lines action in the output context menu and compact Options. Reflow changes display only; Copy retains original logical line breaks. Anchor wrapped output by UTF-16 character and visual row, retain the character across consecutive resizes, and coalesce deferred layout following with one owned timer. Cancel pending restoration on reader input, selection changes and Clear. Verify with `direct/verify_serial_wrap.py`.
- `main/qt/log_follow.py` preserves log anchors, selection, focus and horizontal position around output mutations. Build and Serial opt into `hold_to_pause`: Auto ON follows new visible output unless the mouse/scrollbar is held; release returns to the true wrapped bottom only when output arrived during the hold; a release after output ended (a finished build) leaves the reader where they dropped the thumb until the next output. Wheel/key/manual scrolling must remain usable during idle output, without an immediate resume timer or range-layout snap. Preserve the idle reading anchor through resize/rebuild, and skip restoration for no-content-change output transactions (empty flushes, paused rendering and unfinished ANSI controls). Track actual document contentsChange rather than QTextDocument.revision, which also advances for empty edit blocks. Checking Auto ON resumes, or waits for an active hold to end. Coalesce release callbacks with one owned timer, suppress programmatic scroll feedback, preserve selections/horizontal position and the hold through Clear. Auto OFF keeps the reading anchor through output, release and reflow. Notifications retain their independent reading position. Bootstrap opts into `resume_on_release`: holding or dragging freezes its view, release resumes following immediately even above the bottom, and checking Auto ON resumes unless a hold is still active. Apply the final release after the scrollbar's event handler and recheck the checkbox and held state. Bounded history may evict an anchor and clamp it. Keep assistant HTML fallback reading interaction equivalent to workspace logs and preserve native xterm following. Verify real idle wheel/key/hold events with `direct/verify_performance.py`, serial wrapped geometry with `direct/verify_serial_wrap.py`, and Bootstrap with `direct/verify_controls.py`, using mocked persistence/hardware.
- `bootstrap_console.py` is a windowless holding view (no console) used only while the private runtime's Qt is missing or damaged. Setup restores PySide6 alone, then promotes only the display to the lazily imported `bootstrap_qt.py` view before the elevated installers, other packages and bulk board-tool preparation. Preserve the same setup worker, installer results, durable log and elapsed start time; never restart setup or install Qt into the base runtime again. `bootstrap_dispatch.py` owns one bounded queue and main-thread sink: every remaining event in a drained batch must reach the new sink. Verify with `direct/verify_bootstrap_console.py` and `direct/verify_bootstrap_promotion.py` in isolated fixtures; mock setup, hardware and persistence.
- Release-seed publication in `bootstrap_seed.py` retries only Windows errors 5/32/33, with at most eight rename attempts and six seconds of total backoff. Recheck `lexists` before each attempt and after failures so occupied and dangling junction destinations are never replaced. Never alter ACLs, remove staging or retry unrelated/POSIX errors. Preserve the original exhaustion error, ZIP and staged payload. `direct/verify_bootstrap_seed.py` covers real native held-file publication, persistent failure retention, competing destinations and a real dangling Windows junction in isolated retained fixtures.
- A failed bootstrap step recolors its whole retained output, including subsections and later progress; reset only at the next step. Plain stdout cannot retroactively recolor past output. `direct/verify_bootstrap_download_failure.py` uses real loopback HTTP 503 with the actual downloader and failure callback, but requires the seed explicitly in its fixture and runs no fallback installers. Preserve its partial checkpoint and capture/log evidence; do not call it a complete production setup run.
- Setup uses a resizable PySide6 glass dialog after Python dependency verification. Share theme tokens for status and live progress; persistent QTextCursor anchors must survive log trimming. Closing/hiding must not be undone by the topmost timer. Never unload Qt/shiboken extensions from a foreign or failed partial native import while promoting the view.
- Journal stage headings use visible-block-only circuit divider painting, separate from selectable/copied text. Preserve markers on native snapshot restoration, reflow long headings, and select failed-stage text from the tracked cursor's position using a fresh collapsed cursor rather than its advancing anchor. Update checks start their own top-level stage before skip/offline outcomes. Verify with `direct/verify_bootstrap_headers.py`, controls and promotion fixtures.
- Setup summary stages use larger bold headers, a blank line before each new group, and two-space result indentation. Subsections remain smaller bold headings. Preserve the same displayed summary text in the console and Qt views and restore header type even when the failed-step tag overrides its color. Raw installer details and presenter events remain unchanged. The editor and all tool tabs fill the central workspace without outer margins or pane borders; preserve controls' inner padding, text reading padding, tab focus and splitter handles.
- Setup defaults to a clean activity summary with an explicit Technical details disclosure. `bootstrap_presentation.py` is toolkit-independent presentation only: keep original events flowing to raw details and the durable run log, filter resolver/path chatter, deduplicate success only within a top-level stage and retain warnings, errors and useful failure context. Bound summary history to 700 events/128,000 characters and package rows to 96. Use compact native/Qt progress components rather than drawing text bars in the summary; collapse completed groups, keep real phase percentages and use an em dash when a percentage is unknown. Shorten visible statuses without changing pipeline state. Transfer presenter state and both views' text, selections, scroll anchors and disclosure through promotion; never reconstruct summaries by replaying installer work. Failed-step coloring resets only at the next top-level stage. Glass reflections, rims and chip branding use cached static painting in every palette, with no perpetual spinner or blur effects. Exported SVG/PNG/ICO assets must match the shared brand geometry.
- Qt embeds Python support modules with relative `shibokensupport/*.py` labels. They are virtual ZIP entries, not paths relative to the sketch or process working directory. Exempt only recognized support aliases with the exact `signature_bootstrap.EmbeddableZipImporter`, absent spec origin and verified absolute PySide6/shiboken6 package anchors in the target environment. Continue rejecting foreign package/native origins and arbitrary relative origins; never unload loaded native modules. Verify QtWidgets preimport during warm construction and promotion after a recoverable view error.
- `bootstrap_output.py` reads available pipe chunks and parses newline-free percentages into one live row per download/unpack phase. Route Tool/Platform/Library Manager installation confirmations through `log_ok`, warnings through `log_warn` and final errors through `log_fail`. Mark failed phases interrupted at the last reported percentage; only reported completion or a verified installation completes unpacking. Strip split ANSI controls, decode split UTF-8, coalesce queued progress and preserve bounded delivery plus full raw setup output.
- The offline output queue stays bounded without evicting warnings, errors or clear events. Coalesce progress and evict ordinary chatter first; apply backpressure only on the background setup worker when all queued events are critical. GUI flushes never wait, and shutdown releases waiting producers. Verify burst retention and shutdown with `direct/verify_offline.py`.
- Offline package preparation must preserve the short Windows core junction in all manager and child environments; do not call `resolve()` on that path. `bootstrap_platformio.py` scopes extended Windows destinations to PlatformIO's archive unpacker, retaining ZIP/TAR traversal/link checks and post-extraction verification. Use this guarded bootstrap entry point for builder subprocesses; leave native Linux paths and runtime download denial intact. Verify deep local archives, alias propagation, progress/retries and queue bounds with `direct/verify_offline.py`; never run live setup as a verifier.
- PlatformIO's Atmel SAM/STM32/nRF52 definitions intentionally leave the Unix-only Zephyr `platformio/tool-gperf` optional on Windows. Omit it from Windows preparation only after confirming no board/framework configuration activates it; retain it on other hosts and when any configuration requires it. Preserve every other optional tool and package variant. Never suppress general missing-package or installation failures.
- Collect actual primary package owner/version identities from every board/framework configuration before resolving bare `optionalVersions`. Reassign an optional variant only when the same name and exact version has one observed primary owner; preserve all primary pairs, qualified/external declarations, ambiguous owners and unmatched alternate versions. Builder identities use only their selected primary required specifications. This supports ESP32's ESP-IDF RISC-V toolchain owner migration without fabricating registry requests or editing installed platform manifests. Verify owner migration, late configurations, ambiguity, explicit ownership and inactive alternatives with isolated `direct/verify_offline.py` fixtures.
- AVR/megaAVR Arduino host preparation may share a probe across MCUs only for the exact reviewed version and normalized source fingerprints in `offline_bootstrap.py`. Preserve core, framework script and full package specifications; unknown or changed builders remain MCU-specific. `bootstrap_builders.py` bounds reader queues/tails, streams records, emits elapsed heartbeats, preserves full diagnostic files under `logs/offline-builders-*` and kills child trees on a real timeout. Route SCons through the guarded bootstrap script and explicitly capture Zephyr module child streams; omit envdump dictionaries before logging. Scope Windows `core.longpaths` to bootstrap child environments and preserve inherited Git config entries. Verify with `direct/verify_bootstrap_builders.py`, `direct/verify_builder_output.py`, `direct/verify_bootstrap_processes.py` and `direct/verify_offline.py` using isolated fixtures; no verifier runs actual setup/installers.
- Parallel preparation requires exact reviewed builder sources that cannot mutate shared framework/package state. Serialize unknown/native builders, including shared ESP-IDF virtual-environment preparation. Per-probe project, cache and temporary directories alone do not isolate installed framework writes. Keep compiler job budgets and probe concurrency separate; retain full per-builder logs and fail readiness on any worker error.
- Bound reviewed AVR Arduino probe concurrency by the shared CPU/RAM/storage budget; `--jobs` may reduce it and is capped at the safe budget. Each child receives `--jobs 1` and matching environment configuration so nested compiler jobs do not multiply the probe count. Preserve per-probe project/cache/TMP isolation and global unique log identifiers.
- Windows Zephyr CMake resolves some source paths through the package-store junction. `windows_tool_paths.py` canonicalizes only its `ZEPHYR_BASE` child environment so library names use the same base; leave package/compiler/project arguments short. Apply this in bootstrap Popen and offline subprocess audit handling, including Windows' serialized command-line audit events. Do not patch installed frameworks, bypass readiness or weaken download guards. Bootstrap Python child output uses UTF-8 consistently.
- ESP-IDF's component builder resolves its components base but may retain the source's short junction spelling during `relpath`; this can escape both application and bootloader build folders and collide in the package tree. `windows_tool_paths.py` adapts only absolute Windows paths rooted in `framework-espidf` (including versioned `@` folders) components directories, after confirming canonical source containment. Compute relative suffixes from both canonical paths while preserving short framework/tool/build arguments, SCons conflict detection and all offline guards. Bootstrap uses a reversible context; offline activation installs the adapter once for guarded children. Verify real isolated junction collisions, distinct corrected objects, containment and unrelated/Linux passthrough in `direct/verify_bootstrap_processes.py`; never patch installed frameworks.
- On Windows the ESP-IDF venv inherits the embeddable runtime's `._pth` (`sys.flags.safe_path`), so a script's folder is not on sys.path. `idf_script_command` covers our own calls, but idf.py runs `python idf_tools.py check-python-dependencies` itself, so `_ensure_script_directory_hook` writes `_mcu_flasher_script_dir.pth` into the venv's site-packages wherever `_ensure_idf_python_version` runs. Verify with `direct/verify_micropython.py`.
- A Windows venv's python.exe reads stdlib from pyvenv.cfg `home`. When that folder is gone or lacks `Lib/os.py(c)`/`python3*.zip` (app moved, update replaced `src/_python`, junction alias removed), python.exe exits 1 with "Failed to import encodings module" while `python --version` still exits 0 (103 when home's python.exe is gone). `idf_ready` checks `_venv_home_lost`; `_prepare_idf` calls `_heal_idf_python`, which repoints pyvenv.cfg at the current private Python (same major.minor only, packages kept) and probes with `import encodings`, else recreates. `_ensure_store_folders` creates dist/tmp/builds/wheels. Verify with `MovedPythonEnvironmentChecks` in `direct/verify_micropython.py`.
- `ensure_pip_packages_parallel` builds specs marked `source_only` (esptool; pywebview for its proxy_tools) with `pip wheel` in the download pool, after the pinned setuptools is in `env`: they are published only as sdists, and the embeddable runtime's `._pth` ignores PYTHONPATH, so pip's isolated build cannot see setuptools otherwise. The shared install then needs no index. Never fetch such a spec with `--only-binary`: it chose pywebview 3. Verify with `direct/verify_bootstrap_pip_monitor.py`.
- Every Windows environment holds a whole Python (`python3.dll` beside `python.exe`). When the base Python carries `Lib/venv`, virtualenv makes only a starter for it, and its `._pth` then ignores script folders and PYTHONPATH: MCU Lite's worker died with "No module named 'cloud'" (December 24, copies from the ZIP of December 23). `windows_virtualenv.give_own_interpreter` repairs such an environment at the next start, and `build_release.py` leaves `Lib/venv` out, as Git does. Try Lite on a fresh Windows copy before a release. Verify with `direct/verify_bootstrap_updates.py`.
- A fresh Windows `env` takes PySide6 from the release ZIP's `src/_python` (`windows_virtualenv.reuse_bundled_qt`, hard links, whole wheels by their RECORD only) instead of downloading 260 MB again; a Git clone has none there and uses pip. Verify with `direct/verify_bootstrap_updates.py`.
- Mbed 6.17 needs `setuptools==80.9.0` for `distutils.spawn`/`LooseVersion` and `future==1.0.0` to avoid removed `imp.reload`. Both host setup paths install and validate these providers normally. `mbed_compat.py` preloads their packages only when importing the installed Mbed adapter inside the selected package store, before its bundled future/past can shadow them. Validate pinned distribution/module origins and APIs; reject stale already-loaded providers without evicting them. Bootstrap scopes the lazy finder reversibly; guarded runtime installs it idempotently and never installs dependencies. An additional window's readiness check requires the provider files. Verify synthetic bundled-provider precedence, missing/version/origin failures, package containment and hook/guard preservation with `direct/verify_mbed_compat.py`; no live builders or package edits in verification.
- Reviewed STM32 20.0.0 Arduino preparation groups boards only by exact core and full package specifications after matching platform, framework and nested variant script fingerprints. Its Arduino checks reduce from 163 to 7; retain every other framework's probes and separate checks for unknown or modified scripts. Replan after package preparation so missing scripts cannot grant sharing. Verify isolated signatures and source edits with `direct/verify_bootstrap_builders.py`.
- Scope extended paths to PlatformIO's installer-module copying and cleanup only after canonical containment within the configured package/platform/library store or its `pkg-installing` staging directories. Preserve literal trailing-dot TAR entries; leave global filesystem modules and unrelated/native Linux calls untouched. Verify local TAR entries, deep ZIP/TAR paths, overwrite/version detachment, traversal rejection, junction escapes and hook restoration with `direct/verify_bootstrap_archives.py`; no live install/cache writes in verification.
- The downloader's engine (`arduino_lib_req.py`) keeps the network and archive workflows; `main/qt/package_browser.py` presents them in all three palettes. Advanced URLs live behind **Board indexes**. Normalize comma/newline-separated HTTP(S) sources, validate extensible package structures, deduplicate URLs and retain usable catalogs on source errors. Failed atomic settings writes preserve the previous active/saved list and report failure. Preserve search, installed-item details, version selection, checksum validation and extraction cancellation. Reopening refreshes the per-user theme without rebuilding widgets or losing state. Every download is extracted into its folder and never asks for a format (owner, 2026-12-25, for Main, Lite and Simulator), and starts explicit background preparation; an archive from before remains unprepared until **Prepare board support** is chosen. Retain the previous extracted payload if promotion fails and use nonmodal completion status/history.
  Use bounded static directional reflections and lit rounded rims. Native fields
  and package lists retain solid editing/selection fills. Headings yield to native reading-line budgets on short
  panes; folder, vendor URL and version rows reflow to the available width.
  Fit the complete frame on monitor changes without applying Qt scaling.
  Verify `direct/verify_package_browser.py` in fresh native processes at
  100/125/150/175/200% scale with mocked persistence and no installers.
- `browser_loading.py` validates compact catalogs against source path/mtime/size and schema, rebuilding damaged or stale derived caches. Cache writes are atomic and bounded. Keep large raw JSON out of the RAM cache, publish cached data before HTTP refresh, and use two network workers on constrained hosts (four otherwise). `QtTasks` is the GUI-thread delivery boundary; workers never touch a widget. Search ranking, selected-version status, installed inventories and detail selections use one active scan plus one latest request; cancel stale scans and stop dispatcher timers when idle. Preserve active search on catalog updates, batch list/label delivery and cancel closed-widget callbacks. Verify with `direct/verify_browser_loading.py` using temporary catalogs and mocked HTTP. Its shared fixture is `direct/qt_browser_fixture.py`.
  `CatalogPublisher` compares catalog contents only on the worker and reuses
  unchanged current/queued catalog objects, including cached/fresh deliveries
  queued before the GUI handles either. Never compare a complete catalog in a GUI
  callback. Unchanged completed searches skip list replacement. A bounded
  64-entry schema/path/mtime/size summary avoids reparsing a validated large
  source only to decide whether it needs refresh; application writes revoke
  those summaries even on coarse timestamps. These are optional UI caches,
  never firmware source-byte, package readiness or execution evidence.
  Browser close always sleeps with widget/catalog/search/selection/release
  state in RAM; expose no Quit button. Warm wake neither reloads catalogs nor
  scans installed files. Explicit refresh/folder/package changes and entering
  Installed still request current data. Equal inventories retain visible rows;
  a newly opened Installed page must still receive its first data. Hide pauses
  progress/detail display animations without cancelling user downloads/scans;
  wake resumes only pending display work. Retain internal final-workspace quit.
  Controls marquees use static elision/full contextual tooltips on constrained
  hosts and pause on inactivity, minimization, disabling or hiding. Restore
  animation only when eligible. Signal-blocked port updates/selection rollback
  must explicitly refresh full text/tooltips/timer policy without changing data.
- Settings' legacy `graphics_acceleration` key controls continuous splitter resize, not the GPU. Unsaved defaults use divider previews on constrained devices; preserve explicit choices. Save a complete preference set once and report persistence failure. Reset controls must revalidate target/framework/port and busy state in their callbacks.
- `main/qt/responsive.py` owns current-monitor work-area fitting and coalesced screen/font signals. Qt screen geometry and font widths are logical pixels: never multiply them by DPI/DPR. Use `ui_metrics.py` for coordinate arithmetic, including negative monitor origins and frame clearance. Reflow Controls, serial headers and dialog fields; do not let wide size hints lock compact windows. Preserve saved editor/terminal fonts.
- Bootstrap's cached Windows seed receives one full checksum immediately before
  import. Completed pip downloads may move within their owned temporary root;
  retain copy2 fallback/link materialization and independent installed-package
  verification. Do not apply this wheelhouse shortcut to package-store publication
  or claim a cold Windows setup duration from warm local I/O fixtures.
- Toolbar candidates include native margins/spacing and mandatory action widths;
  choose from actual content budgets and recalculate after label/font/theme
  changes. Keep the primary toolbar's native layout insets symmetric: Qt's
  horizontal toolbar row position uses the left inset vertically. Reserve bottom
  divider clearance in normal and short-window layouts, including after native
  polish and resize/theme changes. Keep Project and Resources visible through
  native QMainWindow toolbar overflow, including 1280/1320 logical widths, narrow-to-wide transitions and
  long project names. A plain VBox toolbar fixture cannot establish that.
  Tool-tab and panel budgets follow allocated pane widths after splitter/sidebar
  changes, even at the same outer width. Verify `direct/verify_toolbar_sizing.py`
  and `direct/verify_responsive.py`; use the native UI `responsive` group for all
  five scales. Preserve saved content fonts, keyboard focus and dirty buffers.
- Detach the same primary toolbar and keyboard shortcuts with the editor; restore
  them above the separate Controls row on attachment. Keep board/port Controls in
  the main window and callbacks/busy state bound to the original workspace.
  Preserve hidden-toolbar keyboard access, focus, buffers and native visibility.
  Verify `direct/verify_detached_actions.py` without live hardware or persistence.
- Ghost Sketch starts in owned temporary application storage. Compile/Upload
  flush temporary inputs without a location prompt; Save/Ctrl+S/Save All ask
  for a sketch name (default `MySketch`) and a location in `GhostSaveDialog`,
  then `plan_ghost_save` creates the sketch's own folder like the Arduino IDE:
  a taken name becomes `MySketch (1)`, `(2)`… without a prompt, and the .ino
  holding setup() and loop() takes the folder's name. Numbering reads storage
  only in the save worker. Lock editing through acknowledged buffer
  flush, source copy (`ghost_source_files`: root sources plus src, src/h, src/cpp
  and data/ Web Bundle files) and model-path remap of every tab, preserving undo/tab
  state. Disable autosave until permanent save; require Save/Discard/Cancel on
  close or project switch even after a clean compile, but never for an untouched
  starter (including text typed and then undone back to it). After acknowledged save,
  `release_saved_ghost` deletes the Ghost session, AI edit history included (owner's
  ask, Dec 16), and `_finish_saved_cleanup` reloads the editor from the saved folder
  unless the window is closing. Deletion goes only through
  `discard_ghost_project_path`, which refuses anything but a marked Ghost session
  in the Ghost store. `discard_ghost_project` first lets the review journal's writer finish: a late write
  made the deletion fail or brought the folder back. Verify the isolated
  `direct/verify_ghost_sketch.py`, `direct/verify_ghost_ui.py` and
  `direct/verify_ghost_renderer.py`; these do not qualify hardware operations.
- Accepted workspace closes must destroy owned WebEngine views/pages while Qt
  still runs; keep refused closes alive and preserve other open workspaces and
  their shared profile. Verify normal exit with `direct/verify_shutdown.py`,
  including attached/detached/reattached editors and close vetoes. A successful
  renderer assertion followed by `os._exit` does not establish normal shutdown.
- Switching tool or source tabs moves nothing outside that tool. `_on_bottom_tab_changed` must not run the settle pass. `PrimaryToolbar.set_responsive_width` alone owns that bar's insets: a second owner in `main_window.py` once moved the whole workspace 8 pixels on every switch. A state must never change a tab's box, font weight or label position: unselected tabs reserve the selected tab's 2px bottom border, and the active source tab uses a text stroke instead of a heavier font, which widened it by 11 pixels. `_balance_spacers` must invalidate the toolbar layout, because Qt ignores size changes on widgets hidden by native overflow and the actions would stay hidden after narrowing a very wide window. Verify with `direct/verify_monitor_matrix.py`; a final geometry check cannot see these bumps, so it counts Move and Resize events.
- `direct/verify_monitor_matrix.py` runs each monitor in a fresh process through `QT_QPA_PLATFORM=offscreen:configfile=...` and `QT_SCALE_FACTOR`, so `QScreen` geometry is real rather than a patched `work_area`. Run `--all` for all 45 monitors and `--render-dir temp/...` to look at them. It is not native window-manager evidence.
- `ui_metrics.workspace_size` and `workspace_minimum_width` hold the sizing policy: fill screens under 1280×800, keep 1440×920 on ordinary desktops, grow to at most 2560×1440, and cap the half-monitor minimum at 960. Under 800 logical pixels high, Controls drops its captions to one row, the inline Upload speed caption yields first, and the action buttons move to Options before the row would ever wrap. The editor takes all spare height; tools start at about 30% of the window, between 170 and 420 pixels. The attached assistant stays in the right column at every compact/portrait width; `_ai_panel_stacks` remains false.
- Main windows permit a complete frame of half the current monitor's available width in Qt logical pixels, capped at 960 on wider monitors so they can also tile in thirds. Subtract measured horizontal native borders from the client minimum, using native QWindow frame margins when QWidget frame geometry has not settled. Recalculate after show, monitor and window-state changes without polling or multiplying DPI again. Allow wider resizing and normal maximization, including saved maximized state. Verify decorated windows with `direct/verify_window_alignment.py` at five scales, including native Wayland and xcb separately; client-only or frameless fixtures cannot qualify desktop snapping. Wayland global positioning is compositor-owned, so do not claim exact left/right placement from ignored move calls. Detached editor and explicit dialog sizing keep their own contracts.
- Verify screen changes and 100/125/150/175/200% scale in fresh processes with `direct/verify_responsive.py`. Couple physical screen dimensions with each scale and taskbar/work-area reservation; convert once to Qt logical pixels. Include half-monitor and full-width windows, portrait and short laptop areas, and chosen content fonts. Assert effective rendered fonts, complete button visibility through ancestors and a complete padded text line. Keep the same hardware-free persistence mocks as the controls verifier. Check full baud digits beside combo padding/arrows and footer visibility. Narrow, short Controls use fewer rows; very short windows retain Timestamps/Skip Compile in Options. Serial Options retains collapsed display/Copy/Clear actions, and all layouts restore when space returns. Reserve Build/Serial output using the document's chosen font, reading margin and scrollbar/frame chrome, and refit after font changes.
- Short-screen pane budgets use the tallest tool's minimum size hint, never the active tool's, so switching tools cannot move the divider. Hidden pages stay at the pane's size through `_size_hidden_tool_pages`, because `QStackedWidget` sizes only the current one and a stale page reports a stale minimum. Keep log views shrinkable while preserving headers and serial send controls. Check every tool tab in the runtime preview. Mock terminal session creation for layout probes; real PTY checks belong in `direct/verify_terminal.py`.
- Terminal tab scroll buttons keep cached palette glyphs for normal, active and disabled states after Qt tab layouts. Native Qt styles can assign standard icons instead of arrow types; identify their scroll actions by the stable button names in fixtures, retain actual click/offset checks and verify rendered ink after repeated layouts and theme changes. Never replace the buttons, take ownership of the application style, or add idle polling.
- All four terminal pages create xterm with `allowProposedApi: true` and `scrollbar: {showScrollbar: false}` (no scrollbar, so the fit addon reserves no width), then call `mcuTerminalEngine(term)` from `terminal_links.js`: Unicode 11 widths, glyph rescaling and the WebGL renderer, falling back to the DOM renderer on context loss and wherever WebGL2 has no graphics card behind it (`failIfMajorPerformanceCaveat`: Microsoft Basic Render Driver, a virtual machine), because WebGL on the processor painted a busy screen at 7 to 15 pictures a second where the DOM renderer kept 60. In the DOM renderer `drawInk` draws lines and blocks as shapes; the text stays in the row, so selecting and copying are unchanged. Both Windows websocket servers use `compression=None`: compressing for the same computer cost ten times the processing. Keep the viewport-scoped CSS hiding the empty `.xterm-viewport`'s native track, and reading padding on the xterm element so fitting subtracts it once. Windows pages add `windowsPty` (`terminal_frames.xterm_windows_pty()`) and `reflowCursorLine: true`, VS Code's settings for the bundled conpty.dll that pywinpty links. xterm holds synchronized output (DECSET 2026) and answers its DECRQM itself, so hosts pass PTY output straight through. Kitty keyboard, win32-input-mode and `scrollOnEraseInDisplay` stay off: `PromptInputTracker` reads plain key bytes. As in VS Code, a row-count change clears the selection. Preserve scrollback, wheel and keyboard scrolling, output acknowledgement and PTY input; do not hide session-tab navigation or edit the vendored files. `direct/verify_terminal_scroll.py` verifies both actual offline pages with fixture transports, computed styles, real wheel/Shift+PageUp events, retained history, viewport fill at lower/fractional scales and no PTY input; verifiers default to `--disable-gpu` (DOM renderer), so also run it and `verify_embedded_viewports.py` with `QTWEBENGINE_CHROMIUM_FLAGS=--ignore-gpu-blocklist` on a machine with a GPU to cover WebGL.
- `_heal_private_python_runtime()`: Restores a damaged/missing `src/_python` from `src/python-runtime` and deletes the `src/_python.previous-*` copies `run.vbs` moved aside.
- `_ensure_platformio_core_prebuilt()`: Downloads pre-built PlatformIO toolchain zip with progress bar, resume, and SHA-256 verification.
- **Strict Private Python Guard**: `src/modules/private_python_guard.py` ensures the application never executes under desktop/system Python. Owner, 2026-12-23: "MUST ONLY USE THE EMBEDDED PYTHON". `platformio_build_env.build_environment` and `arduino_cli_support._cli_environment` put its folder first on PATH, so a recipe that runs `python3` gets it too (`verify_incremental_builds.py`); Lite and the Simulator start with it or not at all.
- Progress reporting is streamed inline with download percent, speed (MB/s), and extraction progress.

---

## Verification & Testing Checklist

- [ ] **GUI Launch**: Verify the private-runtime Python entry and the host's native executable: `MCU_Flasher.exe` on Windows, `MCU_Flasher` on Ubuntu amd64 or `MCU_Flasher-arm64` on Ubuntu ARM64. Record actual desktop double-click execution separately from ELF/source checks.
- [ ] **Hardware core requirements**: Verify fewer than 4 physical cores is blocked (logical fallback if topology unavailable); unknown logical counts stop with a diagnostic. Verify 4/6-core policy and saved job clamping.
- [ ] **Manual Startup Selection**: A launch without an explicit project opens the selector; Ghost Sketch requires deliberate activation. Board and port remain unselected. Compile becomes available after board selection independently of a port; Upload/Reset require the declared transport's readiness. Check again after failed or delayed editor saves.
- [ ] **Critical Operation Protection**: Verify attempting to close the application during active flashing, erasing, or downloading triggers a safety warning and keeps the app open.
- [ ] **Compile Phase Serial Monitor**: Verify Serial Monitor remains open, streaming, and fully functional (Reset DTR, Baud selection, Send bar) while compiling.
- [ ] **Upload Phase Serial Lock & Parity**: Verify Serial Monitor is paused during flashing, switches to Serial Monitor tab after 500ms on success, issues silent reset pulse, and auto-resumes monitoring.
- [ ] **Error Visibility Retention**: Verify failing an upload or compile keeps the Build Console focused so error logs are immediately readable.
- [ ] **Reset on Baud Change**: Verify toggling the setting in Settings Dialog reboots the MCU on baud change when enabled, and preserves state when disabled.
- [ ] **Window ownership**: Resize across compact/wide layouts and verify there are no visible top-level widgets except the main window and explicitly requested dialogs/editor. Verify board banner absence.
- [ ] **Monaco editor**: Verify offline models, dirty tab indicators, drag ordering, keyboard tab navigation and selected/focus contrast in dark/light/Solarized. Verify detach/close/reattach and dirty-buffer renderer recovery.
- [ ] **Project Terminal**: Verify terminal spawns, multi-terminal tabs work, shell switching (`pwsh` ↔ `cmd`) operates cleanly, and Clear and End session operate as expected.
- [ ] **AI Assistant & Edit Highlights**: Verify OpenCode AI panel connects, added/replacement text is static green, removed originals have static red markers/previews, and the dismiss banner clears highlights.
- [ ] **Remote/UNC Paths**: Verify compilation and upload succeed from a UNC share (`\\server\share\sketch`).
- [ ] **Syntax Compilation**: Run `python -m py_compile main/mcu_flash_gui.py` — must pass with zero errors.

### Hardware-free verification

Preserve Bootstrap's chip-branded glass header, concise wrapped status, clean activity view, expandable raw details, compact package progress and preference rows. Start at 70% of the active monitor's full Qt logical screen geometry, with preferred 520×420 floors and shared native frame fitting to the work area; preserve resizing. Reduce card chrome and active package rows on short windows; use a package count with retained technical details when rows would consume reading space. Reserve at least two text lines, text padding and the raw horizontal scrollbar without shrinking content fonts. Verify populated clean and details fixtures in all three palettes. Check wrapped footer bodies remain inside their cards.

Actions must wait for Monaco's WebChannel save acknowledgement, not the immediate `runJavaScript` Promise result. Reload must use the editor's reload/dirty-state routine. Reset workers reserve busy state before dispatch and capture the confirmed target. Prepare and validate ESP32 recovery images before erase; restore only bootloader/partition/boot_app0 for Hard Reset. Keep write failure terminal. Run `direct/verify_actions.py` for isolated lifecycle, recovery ordering and Clean preservation checks. Clean must preserve settings, user source directories and AI edit journals, and report deletion failures.

Use the app's private runtime. On Windows:

```powershell
& src/_python/python.exe -B direct/verify_runtime.py --render-dir temp/audit/workspace
& src/_python/python.exe -B direct/verify_runtime.py --preview-cpus 4
& src/_python/python.exe -B direct/verify_terminal.py
& src/_python/python.exe -B direct/verify_performance.py
& src/_python/python.exe -B direct/verify_build_log_routing.py
& src/_python/python.exe -B direct/verify_build_console.py
& src/_python/python.exe -B direct/verify_platforms.py
& src/_python/python.exe -B direct/verify_windows_board_setup.py
& src/_python/python.exe -B direct/verify_offline.py
& src/_python/python.exe -B direct/verify_bootstrap_board_coverage.py
& src/_python/python.exe -B direct/verify_bootstrap_arduino_sources.py
& src/_python/python.exe -B direct/verify_arduino_source_targets.py
& src/_python/python.exe -B direct/verify_board_declarations.py
& src/_python/python.exe -B direct/verify_bootstrap_seed.py
& src/_python/python.exe -B direct/verify_bootstrap_updates.py
& src/_python/python.exe -B direct/verify_bootstrap_download_failure.py
& src/_python/python.exe -B direct/verify_bootstrap_console.py
& src/_python/python.exe -B direct/verify_bootstrap_promotion.py --report-dir temp/audit/bootstrap-promotion
& src/_python/python.exe -B direct/verify_bootstrap_pip_paths.py
& src/_python/python.exe -B direct/verify_controls.py
& src/_python/python.exe -B direct/verify_browser_loading.py
& src/_python/python.exe -B direct/verify_package_jobs.py
& src/_python/python.exe -B direct/verify_board_preparation.py
& src/_python/python.exe -B direct/verify_board_index_targets.py
& src/_python/python.exe -B direct/verify_arduino_fallback.py
& src/_python/python.exe -B direct/verify_arduino_board_selection.py
& src/_python/python.exe -B direct/verify_platformio_locks.py
& src/_python/python.exe -B direct/verify_custom_board_dialog.py --render-dir temp/audit/custom-board-dialog
& src/_python/python.exe -B direct/verify_package_progress.py
& src/_python/python.exe -B direct/verify_package_coverage.py
& src/_python/python.exe -B direct/verify_projects.py --render-dir temp/audit/projects
```

On Ubuntu use `.venv-linux/bin/python -B direct/verify_runtime.py`. The Windows
terminal probe exercises the real PTY and local xterm renderer, including installed
CLI version commands; it does not authenticate or request AI work. CPU previews
simulate policy and cannot prove timing on a physical low-end machine.
The compatibility workflow targets Ubuntu 24.04/26.04. Its first-launch
job uses the native system Python (3.14 on 26.04); package selection must use
`direct.ubuntu.preflight.normalize_packages` rather than an exact 24.04 branch.
Cross-host OS-release fixtures do not prove native 26.04 or Wayland execution;
report those results separately.
Ubuntu assistant discovery and lifecycle use `direct/verify_ubuntu_opencode.py`
and `direct/verify_ubuntu_ai_panel.py`. Run the native renderer probe with
`xvfb-run -a env QT_QPA_PLATFORM=xcb .venv-linux/bin/python -B direct/verify_ubuntu_ai_panel.py --native-renderer`;
it uses a fake local CLI with real Qt/PTY, isolated persistence and no AI or
hardware requests.

`verify_controls.py` extracts only bootstrap UI definitions and uses a downloader
fixture without its constructor. Keep installation, launch, network and live
configuration writes mocked. Native captures use `QT_QPA_PLATFORM=windows` or
Ubuntu `xcb` under Xvfb, never on the developer's own desktop.
`verify_package_jobs.py` runs real private-runtime lease children against fake
stores under `temp/`: concurrent readers, exclusive/queued writers, cancellation,
crash cleanup, denied writes, atomic preservation, record/retention bounds,
independent readers and full request/coverage files. All backend verifiers must
set `MCU_PACKAGE_EVENTS_ROOT` to their own `temp/` fixture directory when they
exercise package guards.
Host-repair fixtures execute the source-extracted Windows worker with all
installers mocked and the Ubuntu entry point with subprocesses/venv mocked;
check exclusive tool-store phases, early failure release and launch after
release. The Windows repair helper must reject waiting on the GUI thread.
`verify_board_preparation.py` mocks installation/readiness and verifies both
exact NodeMCU identities, reviewed/custom mappings, complete plan preservation,
unsupported frameworks, failed preparation and full per-board coverage. These
checks never run live setup or prove physical flashing.
`verify_package_progress.py` checks focus, stale events, concurrent jobs,
dismissal, themes, compact card placement and deferred catalog refresh.
`verify_package_coverage.py` checks full reports, asynchronous search/filtering,
validation and notification links with isolated report files.
`verify_custom_board_dialog.py` mocks settings persistence and checks literal
platform specifications, failed-save retry, cancellation and all palettes on
short monitors. Keep its actions pinned, reveal focused fields by scrolling and
use `main/qt/responsive.fit_dialog` for measured native frames and negative monitor
origins; never multiply geometry by DPI. Check at 100/125/150/175/200%.

Terminal and Assistant pages fit once, 100 ms after a resize settles (VS Code's
debounce), never per frame. PTY resizes run on `PtyResizer`'s own thread, newest
size wins, so a ConPTY repaint can never block the websocket loop the readers wait
on. Windows panels skip unchanged `SetWindowPos` calls, send them asynchronously
and frame-change only on embed.

`plan_libraries` (`main/core/board_compat.py`) chooses one folder per included
header: the selected core's own copy, then the collections in search order.
Copies turned off in Resources (`shared.disabled_libraries`) never build; another
copy serves the header, or `lib_ignore` drops the name unless a copy in use shares
it. The Build Console reports duplicates on every build.

Cloud records `meta/edited_at` (newest changed source's save time) only when sources
change; an unchanged push adds no revision. The link stores the cloud revision's
source hashes for Cloud Auto-Save (`main/core/cloud_autosave.py`), which works only with
Auto-Save on, waits until nothing is unsaved, never holds a local save, polls every 5 s and pushes at most once per `shared.cloud_autosave_seconds`
(Settings field, 5–3600, default 15). A write the published rules refuse retries without `edited_at`.
Only an actual push animates the toolbar cloud arrow in the owning workspace.
Clear the activity state on acknowledgement, conflict or failure.

Every start runs `missing_defaults` (stat calls, any Python): deleted default board
folders, default board tools, the default ST7789 libraries, or an ESP core without ArduinoOTA are restored in the
Bootstrap window, never blocking an offline start.

Patch persistence, hardware and metadata generation in verifier fixtures; never
write live sketch/cache/journal state. Store screenshots and scratch scripts in
`temp/`. Keep README, Ubuntu notes and generated AGENTS application guidance
aligned. Native Ubuntu and physical board compile/upload results must be reported
separately from local Windows verification.

**Setup purpose (first start).** `src/modules/setup_purpose.py` keeps `shared.setup_purpose`
(`arduino`, `micropython` or `both`; unanswered means `arduino`). Windows Bootstrap
(`BootstrapGUI.ask_purpose`, `BootstrapDialog.show_purpose_offer`) and Linux `launch.py`
(`choose_setup_purpose`, the `purpose_offer` window event, replies `a`/`m`/`b`) ask before any
board, library, toolchain, PlatformIO or ESP-IDF download, in Lite mode too. An installation
with Arduino or ESP-IDF tools already present is recorded silently and never asked. Only the
chosen part is prepared: the Arduino-CLI/PlatformIO/default-board block runs under
`arduino_wanted`, ESP-IDF under `micropython_wanted`, and `startup_ready`/`preflight` accept a
MicroPython-only installation without Arduino boards. Settings adds the other part through
`--install-arduino` (Standard Arduino setup) or `--install-esp-idf`. Verify `verify_setup_purpose.py`.
The project selector mirrors the ESP-IDF prompt for Standard Arduino: `project_dialog.arduino_ready()`
(`wants_arduino()`, True when unreadable) gates the Arduino Ghost Sketch, a new Arduino project and
an existing Arduino sketch (or a folder only a rename makes one) in `_open_validated_project`;
`offer_arduino_setup()` ("Standard Arduino tools required") calls the workspace's `restart_for_arduino`
or `start_workspace_restart(root, mode="--install-arduino")`. Verify `verify_ghost_ui.py`, whose
selector setUp patches `arduino_ready` so no check reads this PC's setup.

**Application update status.** The update shows stage, percentage and elapsed time on the
status line only; `set_progress_shown(False)` hides the bar for it (`progress_shown` event).

**Network drives.** `windows_tool_paths.python_install_path` keeps a `\\server\share`
interpreter in its plain UNC spelling: Windows cannot load Shiboken's DLL through `\\?\UNC`,
so PySide6 never verified when the app ran from a mapped drive. Local paths still use the
8.3 or `\\?\` spelling. Verify `verify_bootstrap_pip_paths.py`. USB drivers install from a
local copy (`windows_components.local_driver_source`), and PnPUtil and reg.exe run with
`driver_setup_environment()`: Bootstrap's TEMP is the app's `.tmp`, on the share when the app
runs from one, and the driver store cannot make its working folder there (setupapi error
0x51B, PnPUtil exit 1307, WCH's "Driver Pre-install failure!"). Verify
`verify_windows_components.py`.

### Repairs belong to setup, never to a flag
- No user-facing message may ask for `--repair` (verify_windows_components `test_no_setup_message_asks_for_a_repair_flag`). Windows setup runs on every start, and the Linux launcher repairs whenever its runtime check finds a problem, so the words are "close MCU Flasher and open it again; setup repairs this on its own".
- Missing bundled USB drivers (installers/CH34x, CP210x universal) are installed on every start with one UAC prompt. A declined prompt is asked again on the next start; only an install that ran and still left Windows without the driver stops after `_DRIVER_FAILED_STARTS` starts (`PromptLedger.failures`). `--repair` stays accepted internally (it clears the ledger).

### Build Console vs Notifications
- The Build Console holds only what Compile, Upload, Clean, Reset and other actions print. Housekeeping (sketch files organized into their src/ folders, project-state saves, background services, cached-build check start, terminal control failures, temporary sketch cleanup, editor recovery, workspace-close refusals, package coordination) is emitted as a `notification`. Guarded by verify_build_console `HousekeepingGoesToNotifications`.

### Libraries are named, never located
- Every log line and notification names a library by its name and version ("Adafruit NeoPixel 1.16.0"), never its folder or a `symlink://`/`file://` path, on every OS. `src/modules/library_names.py` (`library_label`, `hide_library_paths`) does it; `MCUWebBackendAPI.emit` applies it to every `console:log` text and notification message, and bootstrap's PlatformIO output does the same. Guarded by verify_build_console `LibrariesAreNamedNotLocated`.

## Flavour (board options per sketch)

- `main/core/board_flavour.py` reads the board's Arduino `boards.txt` menus from the PlatformIO framework package (`locate_board`), sorts them by id as Arduino IDE 2 does, and picks as each menu's default the option that matches the PlatformIO board's own settings, so defaults add nothing to `platformio.ini`.
- A sketch's non-default choices live in `<sketch>/.mcu_flasher_build_cache/flavour.json`, keyed `platform:board`. `build_settings()` turns them into `board_build.*`/`board_upload.*` overrides, extra `-D` flags, a forced header (`mcu_flavour_<sha12>.h`) for the macros the ESP32 framework defines after board flags (CORE_DEBUG_LEVEL, ARDUINO_RUNNING_CORE, ARDUINO_EVENT_RUNNING_CORE), and `erase_all` (the build hook adds `--erase-all` through `MCU_FLASHER_ESPTOOL_ERASE_ALL`). An option with no PlatformIO equivalent is listed with `supported: false` and refused.
- Upload Speed is one menu with the toolbar's speed: `set_upload_speed` remembers it per sketch and board.
- Lite (`LITE-MODE/python/worker.py` LiteBackend) maps its private copy to the original sketch's cache and Flavour, so Main and Lite share choices and builds. The build identity excludes the display name; `platformio.ini` comparison ignores `lib_extra_dirs` (PlatformIO cleans the build when the file changes). `compiled_cache.claim_operation` lets one window compile or upload a sketch at a time.
- Verify with `direct/verify_flavour.py` (real AVR builds: a Lite-style copy reuses the main build, a pick reaches the build, Restore forgets it).
