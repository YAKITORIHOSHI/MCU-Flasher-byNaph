---
name: mcu-flash-project-hygiene
description: "Maintain hidden AI edit history and its reverts, per-user Windows components with remembered permission prompts and verified CH34x and CP210x staging, SMB-safe source saves and release packaging, automatic Lite board targets, one shared main/Lite package store, verified duplicate consolidation and read-only resource discovery. Maintain MCU Flasher metadata, protected caches/journals, atomic source saves, sync-lock handling, persistent per-user Ubuntu installation, Ghost Sketch ownership, account ticket deletion, dated source-revision records, package publication, isolated Lite process lifecycles, complete Bootstrap source inventories and public release integrity and Windows installer selection. Preserve Ghost Sketch sources through session retirement and share owned Windows terminal drive mappings. Reset a fresh Windows copy’s saved Cloud sign-in and verify its private Python seed."
---

# MCU Flasher Project Hygiene

The AI edit history stays inside the sketch's build cache and hidden on every host;
`hide_ai_history` restores Windows' hidden attribute after copies without opening a
saved file. A revert reads that history and writes only sketch sources, through the
ordinary review journal and atomic saves. Agents the app downloads live in its own
per-user data folder and are never put into a sketch or a release.

**`upload_by_me/` is the owner's folder.** It holds the owner's own network-scan scripts
(`scan.ps1`, `find_esp32.py`). AI agents may read it, and never edit, move, rename, delete,
format or commit it. The app neither ships nor depends on it: Wi-Fi (OTA) boards are found
by `main/core/ota_network.py` over mDNS on every OS.

Windows permission prompts are remembered per component and installer bytes
(`PromptLedger`, per user). Component archives are checked against their publisher's
checksum, unpacked inside their own staging folder and replaced file by file.
The bundled CH34x and CP210x INF packages have separate permission records.
Both install with PnPUtil, with no vendor window, and with TEMP on a local
disk. Check Windows' published packages to decide driver readiness, and finish
the CP210x parameter import only after staging succeeds.

Windows Bootstrap uses a verified portable virtualenv and its pip seed for the
embeddable runtime. Keep the seed with the runtime and its cache inside app data.
Before adopting legacy state on a fresh copy, clear the current deployment's
saved Cloud login and session from the user's vault and record completion in
the copy. Respect existing local installation evidence. Exercise the reset with
a fake vault and an owned application root.

Release packaging may run from an SMB/GVfs checkout. Only an unsupported host
chmod on its owned scratch ZIP is optional; ZIP entry permissions, every byte
hash, complete runtime inventory and genuine access/I/O failures remain checked.
Keep release artifacts and audit reports in persistent project temp storage.

Ghost Sketch publication handles SMB/GVfs refusing rename over an existing empty
folder: only EEXIST/ENOTEMPTY permits the POSIX fallback, after rechecking the
original directory identity. rmdir must refuse newly added contents; preserve a
replaced destination and the temporary original. Verify ghost_sketch on the
share and in native owned fixtures.

Source saves preserve permissions only where supported. A share's unsupported
chmod must not prevent a complete atomic save; ignore only unsupported-mode
errors on the staged sibling, with genuine access, fsync, write, replacement and
conflict failures remaining authoritative. Verify AI recovery in owned fixtures
without reading or changing a live backup journal. Lite derives the selected
board's platform/framework from Main's catalog default and ignores obsolete
Lite framework preferences; no framework dropdown belongs in Connection.


## Shared resource discovery

Lite captures the main native tool store and configured download directory
before environment redirection, reads manifests/libraries without rewriting
main settings or synthesizing package metadata, and uses opaque inventory IDs
for bounded read-only sample access. ZIP viewing never extracts into live stores.
Both products use one physical native package store. Prepared builds hold shared
reader leases and may run concurrently; installs/removals take its writer gate.
Keep the physical store's canonical coordination and the legacy event-root
markers so products/copies with different log roots cannot race.
Consolidate the old Lite store only with no other Lite worker and no package user.
Delete duplicates only after full inventory and byte comparison; move unique
packages and preserve differing contents side by side. Cross-drive migration
retains the source until staged and published bytes independently verify. Keep
unknown content, settings, projects and recovery history. Cleanup touches only
recognized package/cache paths in Lite's retired store, never project caches.
Bootstrap owns first-run runtime preparation and returns to Lite through explicit
launch arguments. Lite's runtime preflight checks headless and portal dependencies;
an owned older installation may supply its runtime without parsing --lite.
Keep source ownership inventories complete for the shared Lite launch helper
and new native/Python resource modules. All checks use owned fixtures.

## Lite process and portal lifetime ownership

Lite's fixed registry helper writes only private Lite state. Run it with a
30-second absolute budget, refuse late result/success publication after Stop,
and retire only an assigned Windows Job or reserved POSIX process group. Never
use an exited leader's reused PID to discover/kill unrelated children. Failed
Windows Job assignment must retire the still-suspended child before any resume.
Developer Access has independent native/modal ancestry while its lifetime remains
tied to the accepting workspace; keep one portal on reopen and preserve taskbar
relaunch identity. Fixtures use injected services and owned temporary state.


Bootstrap source ownership is shared through `src/modules/application_sources.py`.
Use tracked files for Git checkouts and `.mcu-flasher-sources.json` from public ZIPs.
`direct/build_release.py` generates that manifest from the exact committed archive;
new public application folders, including LITE-MODE, must not need a folder-list
edit. Keep private state, runtimes, installers and development scratch excluded.
Legacy ZIPs retain the reviewed copy list with Lite included. Verify user_install
and release_sources in owned fixtures; never infer ownership by scanning arbitrary
user folders. Commit Lite's supplied native launchers, keep their bytes/modes, and
keep Lite Cargo.lock tracked for --locked builds, and
exclude its development evidence from public ZIPs through export-ignore.

## Atomic source access and persistent Ubuntu installation

Source saves stage a sibling, fsync, compare expected disk bytes and atomically
replace; a sharing lock or concurrent external edit retains original bytes and
the unsaved buffer. Never mark a newer model revision saved. A persistent lock
does not justify cache cleaning, ACL changes or terminating a backup program.
Configured Windows synchronization roots use local owned build workspaces;
projects, existing caches and recovery journals remain untouched. Restart Manager
diagnostics query blockers in a bounded owned Windows job, including venv
redirector descendants, and never request shutdown.

Ubuntu installation copies only allowlisted application sources to XDG data
storage, uses native copy2 plus independent source/stage hashes and changed-source
checks, retains interrupted stages and refuses unknown destinations. Runtime is
prepared at the final location, never copied from a venv. Seed only valid bounded
private preferences into a new install; omit accounts, sketches and journals.
Reuse an existing owned installation without downgrading its source. Register
one All Apps entry/icon after complete Bootstrap validation; failure leaves the
old entry intact and --check makes no installation. Verify only in disposable
user_install, file_access and ubuntu_bootstrap fixtures.


Work on the main app (`main/mcu_flash_gui.py` and `main/core/file_utils.py`), native launchers and supporting utilities. Windows attribute helpers are best-effort; Linux uses dot-prefixed containers and must not invoke `attrib.exe` or Windows junctions.

Generated AGENTS instructions keep root-sketch firmware boundaries, use
project-relative paths, and direct agents to the current GUI or a read-only
project-state snapshot instead of embedding machine-specific hardware values.
OpenCode discovers project instructions from the project-root `AGENTS.md`;
`.opencode/` is reserved for project skills and agents. `application_agent_guidance()`
adds application development rules only to application checkouts. Verify the
distinction in isolated fixtures without running metadata generation against
live caches or modifying AI backup journals.
Modify file operations advance the project source revision and refresh current
AI guidance through the existing serialized metadata writer. They must not reset
terminal/assistant sessions, unrelated panels or hardware choices. Keep root
source enumeration current and all verification writes inside disposable fixtures.

Ghost Sketch owns a marked temporary project in application cache storage.
Compile/Upload flush inputs there; explicit Save/Ctrl+S/Save All chooses an empty
permanent folder and copies only supported root `.ino`, `.cpp`, `.c`, `.h`,
`.hpp` and `.txt` sources after editor acknowledgement. Keep build caches and
journals out of that copy. Lock editing through copy and model-path remap;
preserve undo/tab state and leave autosave disabled until permanent save.
Save/Discard/Cancel is required on close or switch even after a clean build,
unless the project still holds only its untouched starter (a dirty buffer whose
text matches it counts as untouched): then close ends its sessions unasked and a
switch confirms them as for any sketch.
Retain the temporary original through failed publication or remap. After
acknowledged permanent save, retain it if an AI recovery-history directory
exists; check only directory existence, never backup contents or `.state`.
Automatic saved-session cleanup is separate from explicit discard. Release only
the exact marked session when eligible; copy no recovery history into the saved
project.
Wait for the old terminal, Assistant and project preparation workers before the
final acknowledged flush and source copy. Protect the temporary original through
retirement failures. Delay deletion after discard or in-place switching until
the sessions using the old project have stopped.
Never clean another project or unrelated temporary storage. Verify with isolated
Ghost fixtures, without generating metadata against live projects.

Saved hardware `upload_speed` describes the current target through
`serial_upload_speed`, never the last ESP upload. Store null for unknown recipe
baud, Arduino CLI and nonserial programmers. Keep `baud_rate` as the independent
Serial Monitor setting. Verify payloads with a mocked metadata queue in
`direct/verify_upload_logging.py`; do not generate them against live projects.

## Preserve ownership boundaries

Developer ticket caches stay partitioned by verified provider and account.
Successful cloud snapshots, including null/empty, retire remotely deleted rows;
network failures preserve the cache. Only explicit unsent creations carry the
private `_pending_create` cache marker; never send it to Firebase or show it in
UI data. Clear it after cloud acknowledgement. Serialize cache reconciliation
with mutations and require cloud-delete acknowledgement before removing the
local row. Verify with mocked HTTP and disposable account caches only.

The configured source container (normally `Documents/_MCUFlasherByNaph_src`; the user may choose another)
contains `Boards`, `Libs` and `Cloud`. Treat `Cloud/MCU/<sketch name>` and
`Cloud/SIMULATOR/<project name>` sources as user-owned working projects. The owner asked for these two folders on
2026-12-27 ("Reorganize the Cloud folder with two types now: - SKETCH - SIMULATOR") and named the first one MCU on
2026-12-29, for everybody ("for the old versions that will download the new one, just add a function that will organize them
all"): `main/core/cloud_folders.py` decides which one, moves the older folders there at a start, and never a folder that is open or whose new place is taken
(`direct/verify_cloud_folders.py`). Opening Cloud never chooses a sketch by itself. The public Firebase provider is fixed in the app;
never generate editable provider settings or use legacy files/vault/environment
values to override it. Keep account credentials in the OS vault and private
account/recovery records outside this shared source folder. When adopting an
older cloud location, copy only validated root sources and the nonsecret cloud
link; preserve original assets, protected build caches and AI journals. Reject
an additional working-folder adoption while the verified old copy is open;
focus its existing window and adopt saved sources only after it closes. Reject
concurrent source changes and never replace a different account's working copy.
Local name collisions require Replace/Cancel, never an automatic numbered
download. Replacement requires the reviewed source/link/folder state and cloud
revision; recovery retains all affected root sources. Do not overwrite an open
target workspace. Preserve unknown assets and protected cache/journal trees.
Recheck remote revision and open-target ownership after staging, before the final
local byte/identity checks. Check each source again before mutation. Failed Pull
rollback must preserve external edits to published files and links; restore only
unchanged attempt-owned files or still-absent deleted paths and report retained
recovery copies when full restoration is unsafe. Track partial staging writes for
cleanup and never roll back or clean through a changed/redirected project root.
Verify native case-only source renames and rollback spellings on Ubuntu, without
changing the Windows case-insensitive behavior. Use
`direct/verify_ubuntu_cloud_workflow.py` for isolated byte/configuration/staging,
permission and host-GCC dependency-path checks; its ESP32 compiler is mocked.

Classify paths before changing attributes or deleting anything:

- Treat root sketch sources and user material as user-owned. This includes
  `.ino`, `.cpp`, `.c`, `.h`, `.hpp`, `.txt`, documentation, assets, and
  unrecognized files or directories. Keep them visible and writable.
- Treat only known app-created paths as generated. The preferred project-level
  container is `.mcu_flasher_build_cache/`; it contains the staged `src/`,
  generated `platformio.ini`, `.pio/` board workspaces, metadata, and AI
  recovery state. Legacy examples include `.pio/`,
  `src/_python/` (private Python runtime), `src/env/` (virtual environment),
  `src/`, `platformio.ini`, `build_artifacts/`, `compiled_builds/`,
  `.mcu_ai_edits/`, app cache JSON files, `.opencodeignore`, `.pio_bootstrap_first_use_*`,
  and generated `AGENTS.md`.
- Never infer that an unknown extension is app-generated. Use an explicit
  generated-path allowlist.
- Treat generic legacy names such as `SKILL.md`, `READ-FIRST.md`, `temp.json`,
  `here.txt`, and `logs/` as user-owned unless content or another reliable
  signature proves the app created them. Never delete them by name alone.
- Never recursively apply hidden, system, or read-only attributes to children.
  Hiding a generated directory is enough and keeps its cache files writable.

## Use the Windows attribute helpers deliberately

- Use `hide_generated_directory(path)` for generated directories. It applies
  the directory hidden bit without changing child files and is suitable for
  NTFS, FAT32, and exFAT.
- Use `hide_hidden_attribute(path)` for known generated files. It clears the
  Windows read-only bit while setting the hidden bit on NTFS, FAT32, and exFAT.
- Call `ensure_file_writable(path)` before overwriting or atomically replacing
  generated files. It clears read-only without removing hidden/system bits, so
  files remain out of Explorer while the app updates them.
- Use `write_generated_text(path, content)` for generated text/JSON metadata.
  It prepares a hidden sibling and atomically replaces the target, avoiding
  Windows hidden-file truncation errors and keeping repeated updates hidden.
- Notification storage also prepares a hidden sibling before atomic replacement
  and preserves existing history when replacement fails. Never fall back to
  copying over the old database. Creation, updates and deletion must return the
  actual persistence outcome; use the isolated notification write/delete verifiers.
- Use `unhide_hidden_attribute(path)` to repair any real user file hidden by an
  older app version.
- Keep `hide_internal_project_metadata(project)` idempotent and shallow. It
  should reconcile known root metadata without scanning build trees.
- Hide generic root instructions and IDE configurations only with an MCU Flasher
  signature/path. Preserve user-authored AGENTS and ignore rules when generating
  instructions. First-use sentinels have the explicit `.pio_bootstrap_first_use_*`
  prefix. Use `direct/verify_hygiene.py` for isolated native attribute checks.
- Schedule startup reconciliation after the workspace is shown and execute it
  in a background worker. Do not repeat the same reconciliation synchronously
  while constructing the project selector. Mock it in all Qt startup verifiers.

## Keep cache and Clean behavior safe

- Avoid duplicate cached-seed hash passes by verifying once immediately before
  import. Finished pip artifacts may move only between this run's owned temporary
  download directories and wheelhouse. Preserve native copy2 fallback and link
  materialization; installed package-store publication retains its independent
  source/staged verification and native Windows metadata semantics.

- Package publication optimizations must preserve independent staged-byte
  verification, source-change detection, native copy metadata semantics,
  same-filesystem absent-destination publication and retained interrupted stages.
  Preserve custom copier behavior and Windows extended-path composition. Measure
  I/O only in owned temp fixtures; never benchmark by rewriting live stores,
  protected caches or recovery receipts.
- Keep each exact board under its canonical
  `.mcu_flasher_build_cache/boards/<host-architecture>/<board-key>/` workspace.
  Keep generated INI, staged sources, `.pio/build/mcu_env` objects/output and
  the successful build receipt together. Arduino CLI uses a certified CLI
  subfolder in that same native board workspace. Do not restore shared or
  family-bucketed binaries into an exact-board build; legacy caches stay untouched.
  Windows compiler launches may use a create-only, verified short junction to
  this canonical workspace. Keep receipt validation and Clean on canonical
  paths; never traverse the compiler alias as a new cache owner. Verify with
  `direct/verify_windows_build_paths.py` using only disposable `temp/` aliases.
- Board switching and framework changes never delete another target's build.
  Check root source bytes and the selected receipt before enabling Skip Compile;
  bind receipts to host, exact identity, build configuration, configured library
  bytes (including custom recipes/assets) and firmware bytes. Snapshot inputs
  before compiling and reject a changed post-build signature.
  Preserve incremental objects while invalidating the selected receipt before a
  rebuild. Verify A → B → A, restart, tampering and failure cases with disposable
  `direct/verify_board_build_cache.py` and Arduino backend fixtures under temp/.
- For remote/UNC network projects, workspaces are isolated on local fast storage
  (under `remote_workspaces/`) to prevent SMB signature file errors and network latency,
  and are cleanly registered for manual Clean operations.
- Preserve incremental objects after ordinary source or linker failures. Repair
  only the selected board workspace after explicit cache-corruption evidence.
- Arduino project Clean removes only that sketch's generated build material after
  confirmation. MicroPython Clean is a refresh (the user's rule): after a plain
  confirmation (the editor's Clean runs it like Arduino's) it removes only
  `__pycache__` folders and receipt-marked root `.venv-previous-<8 hex>` copies,
  never entering `.venv`, `.git`, links, mount points or names ending in a dot or
  space, and keeps every other file (sources, data, AI assistant files, cloud link,
  settings). It refuses home, root and application folders and rebuilds a managed
  `.venv` with rollback (skipped in Offline Mode). Preserve app-owned shared Hard/Soft Reset builds across project
  switches and project Clean. Partition reset storage by native host, exact board
  and framework; validate template/configuration and firmware bytes before reuse.
- Patch `SCRIPT_DIR`, temp-path helpers, and deletion helpers in tests so a test
  cannot remove live caches.

## Native maintenance utilities

- Ubuntu maintenance and repair admission requires native Ubuntu 24.04 or newer.
  Reject older or unknown releases before planning/mutation; never clean or migrate
  projects, settings, credentials, installed resources or AI journals on rejection.
  Keep release fixtures under temp and use older versions for rejection only.

- Keep `cleaner/windows/maintenance.ps1` and `cleaner/ubuntu/maintenance.py`
  separate. Compatibility wrappers in `cleaner/` and `DANGER-ZONE/` resolve
  from their own location, preserve exit codes and default to a read-only plan.
  Mutation requires `-Apply` / `--apply`. Interactive use asks for the exact typed
  acknowledgement; intentional automation after an explicit Fresh request may use
  Ubuntu `--apply --yes` or Windows `-Apply -Force` without asking again. These
  flags retain ownership, changed-plan and running-process checks; they do not
  authorize broader Runtime, shared-store, Stop or system-reset operations.
- Maintenance preserves sketches, all settings, generic logs, protected project
  build/IDE caches and every AI recovery journal. Do not describe it as a
  complete user-state wipe. Source bytecode scans prune protected/runtime trees
  before recursion and preserve unknown cache content.
- Windows Fresh retains portable Python; Runtime additionally resets its
  recognized private runtime. Both use only local Windows env/store/extras
  targets. Normalize drive-root boundaries correctly; aliases are nonrecursive
  unlink targets only when their destination belongs to this checkout's exact
  Windows store or modules. Revalidate markers, receipts and reviewed targets
  after confirmation. Refuse unknown envs, linked roots and changed plans.
- macOS is not supported. `.venv-macos` and `.macos-tools` stay excluded from Git,
  release ZIPs and source updates only so a leftover copy is never shipped.
- Ubuntu uses system Python to remove its validated `.venv-linux`; Runtime also
  handles receipt-authenticated native tools/extras. Removing the shared XDG
  store needs `--include-native-store` and a current Linux/architecture receipt.
  Retain other architectures, all Windows resources and system packages.
  Native descriptor-relative deletion must not follow venv interpreter links.
  Native Arduino CLI/OpenCode receipts may identify linux-amd64 or linux-arm64;
  validate ELF64 CPU bytes against the recorded architecture before recognizing
  an owned tool for cleanup. Legacy OpenCode receipts without architecture are
  amd64-only. Runtime discovery separately requires the current host CPU, so a
  copied owned tool can be reset safely without ever executing it on the wrong CPU.
  Python 3.14's `bin/𝜋thon` link is recognized only when it resolves to that
  environment's own `bin/python`; a different destination remains a refusal.
  In a receipt-authenticated native store, admit packaged file/directory aliases
  only when their final existing destination stays inside that exact architecture
  tree. Unlink aliases through the descriptor boundary; never traverse them.
  Refuse broken, cyclic, external and cross-architecture links before mutation.
  Accept the venv's standard Python-generated `.gitignore` only by its exact
  generated bytes, retaining custom/linked content and revalidating after preview.
- Cleanup refuses running app/package operations and never kills them to unlock
  files. The separate legacy Windows Stop entry point requires explicit
  acknowledgement, captured creation identity and exact owned entry/executable
  boundaries. A root appearing in another program's arguments proves nothing.
  A permission-denied Linux executable probe may skip only the recognized
  systemd user manager, its PAM helper or the SSH agent when command, process
  name and exact kernel service unit all agree. Unknown inaccessible processes
  still refuse cleanup; never bypass the process check wholesale.
- Driver and Windows system reset/repair entry points remain native and explicit;
  preview does not elevate or run repair. Driver selection requires a supported
  original INF and exact OEM package identity. FullReset is a separate opt-in
  for shared dependencies, with closed-program and installer preflight.
  Diagnostic captures belong under `temp/audit/crash-diagnostic`.
- Verify with `direct/verify_windows_maintenance.py` and
  `direct/verify_ubuntu_maintenance.py` using disposable fixtures under `temp/`.
  Mock process/hardware calls and exercise link, ownership, interruption and
  read-only preview boundaries. Never run a live cleaner or system repair for
  verification. Record native cases skipped on the current host.

## Clean fresh check before every push and release

Run it every time before pushing to GitHub `main` or replacing the release asset (the
user's rule, 2026-11-26): what is published must behave like a first download, with
no AI agent downloaded and no dependency prepared.

1. Stage exactly the commit to publish with `git archive HEAD`, plus the hydrated LFS
   installers when needed, into a new folder under the scratchpad; never test the
   working tree. Confirm it holds no `.ai-agents/`, `.venv-linux/`, `.ubuntu-tools/`,
   `env/`, `src/_python/` (the live runtime; Git tracks only `src/python-runtime/`),
   `src/.user-data/`, `node_modules/`, `__pycache__/`, `logs/`,
   `temp/` or settings (`src/gui_config.json`).
2. Run its first launch in an isolated home: HOME and every XDG_* folder inside the
   stage, DISPLAY and WAYLAND_DISPLAY unset, under `systemd-run --user --scope -p
   MemoryMax=8G` (the scratchpad is tmpfs, so files count as memory). Run
   `direct/ubuntu/setup.py` and confirm Bootstrap prepares the runtime from nothing.
3. Confirm the fresh state: Frost White (`DEFAULT_THEME`, no theme saved), OpenCode
   listed as built in and every other agent as downloadable, nothing in `.ai-agents`,
   and a new sketch given only `AGENTS.md`, `.opencodeignore` and `.agents/skills`.
4. Build the ZIP from that commit with `direct/build_release.py` and run
   `direct/verify_release_sources.py`: no `.ai-agents`, environments, settings or logs.

Push and publish only after it passes, and say what could not run here (the GUI
first run needs a display or Xvfb; this machine has neither, and there is no CI).

## File distribution conventions

When replacing a named public release asset, build and verify the replacement
from the exact tested commit first. Preserve the requested release/asset name,
retain the old asset until the staged upload verifies, and verify the published
size and SHA-256. Do not clean live state to prepare a ZIP. CMD's local supervisor
storage is local and owned by the workspace. Terminal and Assistant CMD users
lease the same temporary share mapping. After each helper's Job is empty, release
its lease and verify the recorded drive still points to the original share before
releasing the last mapping. Preserve existing and reassigned drives.
Optional component and source refreshes always install; the app has no Skip
Updates box and ignores a saved `skip_updates`. Only `MCU_FLASH_GUI_SKIP_UPDATES`
(offline deployments) skips them, checked before optional mutations; required
dependency repair remains independent. The committed `src/dbs/bootstrap_config.json`
stays `{"skip_updates": false}` so older Bootstraps that still read it keep updating.
Never use a skipped update as grounds for Fresh cleanup or replacing an
unidentified/newer source copy.

For a public Fresh request, run the needed private-runtime integrity verifiers
before applying cleanup: Ubuntu Fresh removes `.venv-linux`. Review the native
cleanup plan, apply only its authorized owned targets and retain the process
guard. If active application/package work blocks cleanup, report the blocker;
do not kill it or bypass the guard. Cleanup and public packaging are separate:
Fresh preserves settings, accounts and recovery data, while archive selection
excludes them without deleting their working copies.

Packaged Windows releases require the complete `src/_python/` private Python
distribution and its installed packages. Git tracks Python's embeddable package as
`src/python-runtime/`, which `run.vbs` copies to `src/_python/` whenever that copy is
missing, damaged or carries another `mcu-runtime.txt` line (moving its packages over);
preserve both during fresh release preparation and do not classify them with
disposable `env` / `.venv-linux`. Windows must not depend on system/PATH Python.
The ZIP leaves out only debug-only files (`*.pdb`, `*.debug.pak`, `*.debug.bin`,
about 224 MB), which the release Qt and Python never load (`debug_only_runtime_file`);
the checkout keeps them.
Use `direct/build_release.py` after committing release sources. It combines
committed defaults, verified materialized LFS installers and the local private
Windows runtime, then verifies every archived file. The committed `.gitattributes`
selects the CP210x and CH34x driver folders and the WebView2 installer for public
archives. Hydrate and verify the selected LFS files for the release ZIP. Missing runtime files must
stop packaging. GitHub source archives alone are not a packaged Windows release.
Place project files directly at the ZIP root, with `main/`, `src/` and
`LAUNCHER/` beside the root entry files; never add a checkout-name wrapper.
Verify exact archive names, hashes, sizes and executable modes against its manifest.
Keep user state, package stores, protected caches and audit fixtures out of
release ZIPs without deleting them from the working checkout.

Before a requested Git push, inspect the intended source diff and tracked ignored
files, check repository integrity and verify installer bytes against committed
LFS SHA-256/size receipts. Keep materialized installers out of ordinary Git blobs;
an unavailable LFS filter can make unchanged hydrated files appear modified.
Check tracked state and credential findings without printing secret values; the
fixed public Firebase client configuration alone is not a credential. Update
release descriptions and agent guidance when behavior changes, preserving actual
platform and preview limits. Build the ZIP from the intended committed revision,
verify every archived file and retain its SHA-256 manifest before distribution.

The public `LAUNCHER/` folder contains `WINDOWS.exe`, `UBUNTU`, `UBUNTU_ARM64`,
`FEDORA`, `FEDORA_ARM64`, `LINUX_MINT` and `README.md`, without
`.desktop` entries. Preserve Unix executable modes and matching ELF CPUs/Windows
GUI PE headers. Fedora and Mint entries dispatch to the same guarded `run.sh`. There
is no macOS entry.
Rebuild every Linux entry on its native CPU from the same source and commit those
bytes together. Windows
ARM64 stays refused. Record per-host evidence in `audit/PLATFORM_VERIFICATION.md`;
USB upload on Mint and Fedora is unqualified. The shipping GUI
is Python/PySide6; native Rust preview receipts do not expand shipping support.
Use `direct/verify_launcher_folder.py` and `direct/verify_release_sources.py` for
isolated launcher and archive-selection checks before Fresh removes their runtime.

Files generated at runtime or holding user-specific state belong in dedicated
subdirectories, not the project root:

- **`src/dbs/`** — Settings and config files: `bootstrap_config.json`,
  `arduino_browser_settings.json`, `arduino_cli_path.txt`, `dbs_notif.json`.
- **`logs/`** — Runtime logs and diagnostics: `error_log.txt`, `session_backup.json`,
  `temp.json`.
- **Project root** — `compile_commands.json` stays at root for clangd/IntelliSense
  but is marked with `attrib +h` (Windows hidden) to keep Explorer clean.

When moving files into new subdirectories, always update all dependent imports,
path references, and fallback logic in the same operation.

Bootstrap source updates stage their clone/rollback material and commit record
in the copy's own state, `src/.user-data/<system>/state`, which updates never
replace (`_PROTECTED_PREFIXES`). Everything a copy writes stays in its
`src/.user-data/<windows|linux>`; Bootstrap and the launchers move what
earlier versions kept outside (`reclaim_outside_data`). The exception is the
download folder (Boards, Libs, Cloud): it stays in `Documents/_MCUFlasherByNaph_src`
or the user's chosen folder, is recreated there when missing, and a copy an earlier
version moved into `src/.user-data/downloads` returns only when Documents has none. A verified blobless
checkout stays there as `source-cache` (beside `update-state.json`, at most 512 MB)
so the next update downloads only the file contents it lacks; it is claimed by an
atomic rename, every file is written again from Git's objects before use, and it is
kept only after a verified install. It is owned state: never package it or copy it
into an installation. They may replace only
verified tracked application source files. Preserve `src/dbs` settings, user
instructions, project/build caches, private runtimes, installers, catalog data
and active launchers. `MCU_Flasher_APK/` is never installed either, and
`.gitattributes` keeps it out of GitHub's source downloads. A source checkout is managed by Git and must be skipped.
Never package a public ZIP by hand: one hand-made v11 ZIP recorded a commit amended
before pushing (`7710ca7`). GitHub answered 404 for it, so those copies never updated
and lost Developer Access fixes. Records now carry `committed_at`, and a 404/422
comparison falls back to that date. The tracked record names a published commit; a
`legacy-source-record-7710ca7` tag keeps the orphan comparable for older updaters.
Ubuntu installations copied from a checkout record its HEAD instead of the tracked file.
Defer source replacement while any workspace is live. `build_release.py` writes the
release's commit to `src/dbs/source_revision.json`, and every applied update rewrites it,
so the record travels with the folder. An update never moves a copy backwards: the updater
asks GitHub how the branch relates to that record and to any per-user applied commit, and
replaces source only when the branch is newer than all of them (a rewritten branch only if
its commit is the later one). When the API is unavailable, Windows Bootstrap can
fetch a bounded Git history and require every installed record to be an ancestor.
A copy with no record is left alone. So publish a public ZIP only through `build_release.py`, which refuses one
without its record: older copies still treat a missing record as older than `main`, and
went back to two-week-old code that way. `main` is what every installation follows, so keep it
moving with releases, and remember that pushing it reaches every installation on its next
launch, which makes it a rollout decision of its own.
Do not treat a source refresh as a packaged release: it cannot replace the verified Windows runtime
or establish release qualification. Keep Git LFS installer objects unhydrated
and use `direct/verify_app_update.py` and `direct/verify_ubuntu_launcher.py`
with disposable fixtures for source-update changes.

## Git repository hygiene

- Shared archive path helpers add the `\\?\` namespace only on Windows. On
  Linux they must retain native absolute paths; otherwise extraction creates a
  relative backslash directory outside its staging tree. Verify actual seed
  extraction containment with `direct/verify_bootstrap_seed.py` and native/Windows
  path spellings with `direct/verify_bootstrap_archives.py`. A copied
  `_/home/.../temp/audit/bootstrap-seed-fixtures` tree may be old fixture residue;
  prove its contents/ownership before relocating it, preserve it under `temp/`,
  and exclude audit artifacts from release archives.

- **`.gitignore` is authoritative.** Files committed before their ignore rule
  existed remain tracked until explicitly untracked with `git rm --cached`.
  Periodically audit with `git ls-files -ic --exclude-standard`.
- **Never track compiled artifacts** that can be regenerated from source:
  `*.res`, `*.o`, `*.d`, `*.bin`, `*.elf`, `*.pyc`, build caches.
- **Never track machine-specific files**: `compile_commands.json`, `.clangd`,
  `src/gui_config.json`, `arduino_cli_path.txt`, notification databases.
- **Dev scratch files** (`___*.py`, `old-*` reports) must be gitignored and
  untracked before pushing.
- **`.gitattributes`** — Only include LFS rules for paths that actually exist
  in the repo. Remove stale rules for deleted directories. Git LFS files belong
  in `installers/` only: installed copies' updaters refuse an LFS file anywhere
  else, and they run the updater of the commit they hold, so a newly protected
  path cannot unblock them.

## Audit workflow

1. Search for every create, write, move, replace, and delete site for generated
   project paths.
2. Verify the parent directory is created and hidden using the directory helper.
3. Verify generated files are made writable before writes and hidden afterward
   where the filesystem safely supports it.
4. Verify unknown user files and all supported source extensions stay visible.
5. Verify cleanup is allowlist-based and cannot escape its project/cache root.
6. Add focused `unittest` coverage with temporary directories and mocked Win32
   attribute calls. Do not require a board, COM port, PlatformIO download, or GUI.
7. Run focused hardware-free verifiers with the app's private runtime; keep all
   persistence and deletion fixtures under `temp/`. Use the maintenance verifiers
   for standalone cleanup utilities and the app verifiers for GUI Clean changes.

## Low-end device constraints

- Prefer a single shallow project-root pass over recursive traversal.
- Avoid rewriting unchanged files or touching every object in a cache tree.
- `write_generated_text()` compares bounded current content before replacing equal metadata; keep hidden/writable attribute repair without needless chmod calls. Settings transactions retain atomic cross-process merging and authoritative save failures while skipping equal portable/per-user copies.
- Treat slow HDD/removable/network storage separately from CPU speed. Keep storage hint probes read-only, bounded and off the UI thread; preserve exact-board incremental objects and actual-byte source validation on FAT/exFAT. Verify I/O counts and equal-size/coarse-timestamp edits in isolated `direct/verify_storage_io.py` fixtures, never live caches/journals.
- Keep attribute calls best-effort; a cosmetic hiding failure must not block a
  compile, save, upload, reset, or project open.
- Preserve shared frameworks/toolchains and exact-board incremental state.
- Arduino CLI board choices are local user settings scoped to vendor index,
  package, architecture and exact board ID. Default to PlatformIO and no CLI
  choices; do not migrate old prepared targets into automatic opt-ins. Disabling
  a board retires its CLI routing and future preparation, preserving already
  installed cores, download archives and certificates until explicit cleanup.
  A chosen board can still require its vendor's shared compiler package. Keep
  Windows and Ubuntu native tools/stores separate during preparation and cleanup.
