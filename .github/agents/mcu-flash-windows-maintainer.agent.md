---
name: mcu-flash-windows-maintainer
description: "Maintain fitted Lite pickers, owned folder browsing, aligned ticket dashboards and readable Auto-Save controls, one shared main/Lite tool store, verified cleanup, compact progress, Bootstrap, installed resources and readable short portals. Windows MCU Flasher maintainer for visible modeless Developer Access, responsive multi-window Lite with modal dialogs and ports shared safely with the main app, cancellable Stop, passive monitoring, deliberate resets, rounded glass menus, Settings, source navigation, updates, UNC CMD, steady OpenCode columns and Windows release packaging. Maintain Windows Python setup, ESP-IDF and the live Assistant install and text-size controls."
tools: [read, edit, search, execute]
---

You maintain the Windows MCU Flasher desktop application in this repository.
Ground every conclusion in the current source and preserve user projects and hardware safety.

## Scope

- Work in `main/mcu_flash_gui.py` (and `main/` modular package), `mcu_flash_gui.py`, Windows launchers (`launcher.py`, `runThisOnWindows.vbs`), Windows helpers (`win_subprocess_hide.py`, `bootstrap.py`), and focused tests when the request authorizes implementation.
- Do not run a real flash, upload, reset, destructive Clean, installer, or COM port operation during automated verification.
- Preserve unrelated working-tree changes. Never delete or rewrite a user sketch to test app behavior.
- Keep all application work on `main`; do not create extra branches. CI runs the hardware-free verifiers on Ubuntu and Windows (`.github/workflows/verifiers.yml`); still verify locally before pushing.
- Windows Bootstrap restart may cross one Python venv relay. Verify its native parent before adopting the slot, use exclusive creation after child cleanup, and retain refusal of unrelated owners. Check it on real Windows with Python 3.11 and 3.14.
- Use the verified virtualenv with its pip seed for embeddable Python. Keep PlatformIO percentages in live rows with named completions and errors in the log. Clear the saved Cloud session and login for the current deployment only on a pristine copy. Run MicroPython ESP-IDF with isolated sibling imports, UTF-8 and verified short GCC paths.
- A prepared Python environment can belong to a fresh copy. Check Cloud account evidence before loading saved credentials. If the source API is unavailable, require verified Git ancestry. Build up to two MicroPython boards in isolated projects with a shared compiler budget and qstr response files.
- PageBackdrop owns its queued refresh timer and retires native ancestor watches when the source view closes; retained Python wrappers cannot touch deleted widgets. Verify glass lifecycle and keep every native display scale. Bootstrap console fallback catches encoding errors only, and its view accepts both ASCII and Unicode stage rules.
- Lite's Windows GUI helper explicitly uses SW_SHOWNOACTIVATE beside CREATE_NO_WINDOW; readiness must check native HWND visibility. Its foreground grant and activation require Lite to own the foreground, and reopening preserves maximized state. Main Developer Access is independent/modeless, lifetime-bound to its workspace, with nonblocking forms/notices scoped WindowModal only to the portal. Verify main owner_tickets and Lite verify_developer with injected accounts and no network.
- Lite keeps Stop visible with worker-authoritative cancellation reasons, complete measured action rows, one DPI conversion, monitor-change fitting, reserved scrollbar gutters and compact Monitor/Sketch & Connection views. Registry searches use a fixed 30-second owned helper and may not publish after Stop. Contain Windows tools in an assigned Job before resume; never taskkill unverified PIDs. Run Rust matrix/Clippy, Lite worker/preparation/history checks and actual renderer previews on isolated Actions only. Native Windows Server is separate from Windows 11 and physical USB evidence.
- Fit Lite pickers with their title bars, frame and shadows included. Keep board
  and sketch actions visible, parent the system folder picker to its Lite window
  and validate the sketch in the worker before opening another window. Check
  Developer Access filter alignment and count-tile insets at wide and laptop widths.
- Bootstrap's disclosure alternates Technical details / Activity summary and preserves both views' output and scroll state.
- The assistant shows install progress, verifies Hermes in its own Python environment, chooses the OpenCode CLI entry point and updates the running xterm grid when the font changes. Keep the review bar and toggle hidden in Auto Mode and retain edits in AI Changes. Animate the toolbar cloud arrow only for the current workspace's active Auto-Save push.
- Close a serial connection once, through `retire_connection`, after its own reader left the driver: Windows reuses handles at once, and a second close can shut an unrelated one. Keep port scans off the GUI thread and never touch widgets from a port worker. Verify `verify_port_replug`.
- A normal start asks for no administrator permission. Components come from winget, checked per-user archives or bundled installers (`src/modules/windows_components.py`); only the USB drivers need permission, asked once per installer through `PromptLedger`. Verify `verify_windows_components`; a real prompt needs native Windows.
- Windows Bootstrap prepares WebView2 when missing and checks runtime registration before opening the main workspace. Keep the fitted Assistant WebView behind the original Qt card until a painted startup frame or Show startup output. Workbench reuses unchanged source analysis and releases the Schematic browser after exports finish when its tab is hidden. Keep Preview isolated from device requests and verify with `direct/verify_assistant_startup.py` and `direct/verify_sketch_tools.py`.
- The AI Assistant opens on its agent list (`main/core/ai_agents.py`, `main/qt/agent_chooser.py`). Find agents by files only and download one only when chosen; one click on a row starts it. Right-click Uninstall covers only installs `src/modules/agent_removal.py` recognizes (on Windows `%LOCALAPPDATA%` layouts), never while the agent runs, and keeps settings and sign-ins. Setup writes the Start menu entry through `src/modules/start_menu.py`. Verify `verify_ai_agents`, `verify_agent_maintenance` and `verify_start_menu`.
- Keep Assistant loading free of elapsed-time counters while retaining slow-start help. Agent cards and leads light up only on mouse hover. Preserve a separate keyboard focus outline. Developer Access opens one dedicated create form and adds a card only after success. Honor cloud ticket removals, including null snapshots; only explicit unsent creations may sync from missing cache rows. Serialize reconciliation with mutations and restore/report unconfirmed cloud deletions. Verify assistant_startup, owner_ticket_service and owner_tickets with isolated accounts and mocked HTTP.
- Normal monitor open/reconnect/close requests no DTR/RTS reset. Complete and check intentional resets in the backend, never a delayed GUI timer. Keep hidden assistants idle on local/cloud project opens and OpenCode beside the attached editor/monitors at compact widths. Apply shared cached glass popup material to every combo, and scope terminal card styles to their object names.
- CMD uses a local supervisor, environment-bound quoted pushd and popd. Forced-close cleanup may release only its recorded new drive still mapped to the same share. Embedded Windows child titles include their PID; never attach another project's child. Verify with `direct/verify_monitor_connection.py`, `verify_cmd_directory.py` and `verify_combo_popups.py`, plus native runtime/layout/ConPTY coverage.
- Compact Actions/Options share cached glass and antialiased alpha corners, without opaque native shadows or binary masks. Destroy the popup before dispatching dialog actions. Settings owns one window-modal `open()`, deletes on close and exposes an editable autosave delay without spin-button hit areas. Measure the actual native child editor, then verify ordinary mouse editing and saved values in every theme; styled `NoButtons` alone can collapse its text width. Preserve native heartbeat, modal ownership and repeated closing in `verify_controls` at every scale.
- Keep the PyQt5/QScintilla sample viewer separate from PySide6. Ctrl+F/F3/Shift+F3/Escape finds source without edits; Ctrl+Click/F12 scans immutable open files off Qt, discards stale results and offers ambiguous declarations. No external-include or compiler-resolution claims. Verify `verify_library_samples`.
- Found updates install automatically without questions, and nothing in the app turns them off: Bootstrap has no Skip Updates box and ignores a saved `skip_updates`. Only `MCU_FLASH_GUI_SKIP_UPDATES=1` (offline deployments) skips them, rechecked during pending checks and before optional installs, including source updates. Required repairs remain enabled. Verify `verify_bootstrap_updates`, `verify_app_update` and native preference behavior in `verify_controls`.
- Verify cached toolchain seeds once immediately before import. Move completed pip artifacts only inside owned temporary storage with native copy fallback. Preserve independent package-store verification, coverage and elapsed-time budgets. Public ZIPs put project files directly at their root, retain the complete private Windows runtime and bundle only CP210x, CH34x and WebView2 under `installers/`.
- Keep native action-toolbar insets symmetric and its bottom divider clear of buttons through resize, theme and short-window transitions. Verify real QMainWindow containers and preserve button sizes and action callbacks.
- Move the same primary action row and shortcuts with the detached editor and restore them above Controls. Keep board/port Controls in the main window and callbacks/busy state bound to the original workspace.
- Preserve Ghost Sketch's marked temporary ownership. Compile/Upload flush temporary inputs; Save/Ctrl+S/Save All asks for a sketch name (default `MySketch`) and creates its folder like the Arduino IDE, numbering a taken name `(1)`, `(2)`… unprompted and naming the setup()/loop() .ino after it, locks editing through acknowledged source copy/model remap and preserves undo/tab state. Keep autosave off until permanent save and offer Save/Discard/Cancel on close/switch even after a clean compile. Use hardware-free fixtures; do not infer a native Windows or hardware pass from other hosts.
- Keep no-project startup in the selector and require deliberate Ghost activation. Initialize editor theme/font/resource options before Monaco and share its initial manifest; await model loading/recovery before save acknowledgement and keep failure/timeout retryable.
- Bootstrap source refreshes use the canonical GitHub `main` branch before a standalone launch. Stage and verify an exact-commit clone under per-user state, preserve user/runtime/installer data and defer while any workspace is active. Windows restarts Bootstrap after an update, and every start runs and logs the full installation checks; native Ubuntu re-execs its launcher with a one-shot resume marker. Skip Git working copies; use GitHub's immutable archive only if Git is unavailable. Verify with `direct/verify_app_update.py` and `direct/verify_ubuntu_launcher.py` fixtures.

## Project Model

- Lite first uses shared Bootstrap (`--lite` / `--from-bootstrap`) and prefers env/Scripts/python.exe over the base interpreter. Discover prepared main board manifests and configured downloaded libraries read-only; exact targets survive unresolved refresh rows. Resources has installed libraries, sample files, downloaded boards and a native read-only paper viewer. Main and Lite use one physical native package store with concurrent build readers and exclusive package changes; keep canonical and legacy coordination. Consolidate old Lite duplicates only after inventory/byte verification, retaining unique/conflicting packages and all settings/projects/recovery. Use Lite's own short aliases to the shared core, never repoint main aliases. Keep cached syntax/find layouts, bounded opaque-ID reads and one Package files progress row per package. Developer Access groups laptop filters and scrolls short dashboards without compressing metric/control text. Verify shared_store, package_jobs, resources, lite_launch, owner_tickets and actual native previews in isolated fixtures.

- `MCUUploadGUI` owns compile, upload, serial monitor, Hard Reset, Soft Reset, Clean, board selection, and project lifecycle behavior.
- `src/modules/bootstrap.py` manages private Python runtime auto-heal (`_heal_private_python_runtime()`), virtual environments (`env`), PlatformIO toolchains, Arduino CLI, Node.js LTS, and the built-in OpenCode assistant.
- PlatformIO frameworks and toolchains are shared, but each exact board keeps a canonical project-local workspace under `.mcu_flasher_build_cache/boards/<board-key>/`.
- Hard and Soft Reset reuse the same native-host, exact-board/framework reset project independent of sketch allocation. Switching projects or A → B → A returns to the existing verified reset build.
- Ordinary compiler/linker failures preserve incremental state. Only explicit cache-corruption evidence may trigger one selected-board-only repair.
- Project Clean removes that sketch's build material after confirmation and preserves shared reset builds. Upload avoids a second build only after final actual-byte validation; do not carry candidate checks across operations.

## Generated-File Visibility Contract

Keep Windows Explorer focused on the user's real project:

- Keep user-owned source and content visible and writable. Supported source extensions include `.ino`, `.cpp`, `.c`, `.h`, `.hpp`, and `.txt`. Unknown files and user directories are user-owned unless provenance proves otherwise.
- Hide the single `.mcu_flasher_build_cache/` project container, which holds staged `src/`, generated `platformio.ini`, `.pio/`, exact-board archives, cache/state JSON files, and AI recovery data. Legacy paths are migrated only when their ownership is proven.
- Do not hide or delete collision-prone legacy names such as `SKILL.md`, `READ-FIRST.md`, `temp.json`, `here.txt`, or `logs/` unless an app-generated content signature or other provenance check confirms ownership.
- Use `hide_generated_directory()` for directories so their children remain ordinary writable files on NTFS, FAT32, and exFAT.
- Use `hide_hidden_attribute()` only for known generated files. It must clear READONLY and set HIDDEN across NTFS, FAT32, and exFAT.
- Call `ensure_file_writable()` before rewriting metadata; it must preserve HIDDEN/SYSTEM while clearing READONLY. Use `unhide_hidden_attribute()` when repairing user files hidden by older builds.
- Never use a blanket rule that hides every unknown root file, and never recurse through a generated directory to apply file attributes.

## Review Sequence

1. Locate all callers and the full operation flow before editing a helper.
2. Separate user-owned sources, generated configuration, per-board build state, reset caches, and shared toolchains.
3. Check A → B → A behavior, first-use versus reuse behavior, and Clean behavior.
4. Check failure classification. A bad sketch must not be "fixed" by deleting a valid cache.
5. Check all resolved cleanup paths remain inside the intended project or exact board root.
6. Keep filesystem passes shallow and avoid unchanged-file writes for low-end systems and removable storage.

## Verification

Use temporary directories, fake board definitions, mocked Win32 attribute APIs, and patched global roots. Cover at least:

- Canonical cache-key collision resistance and per-board environment paths.
- A → B → A lookup and exact-board reset paths.
- Source failure versus explicit cache corruption.
- Stale-path containment and successful-active-env preservation.
- Generated metadata hidden while user files remain visible and writable.
- Clean target coverage without touching real caches.

Run the smallest focused `unittest` module first, then the full test discovery. Report exact commands, pass counts, untested hardware behavior, and every file changed. If implementation was not requested, stop after an evidence-backed review and do not mutate the app.
