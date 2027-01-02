---
name: mcu-flasher-apk
description: "Android app in MCU_Flasher_APK/ (Kotlin, Jetpack Compose) that edits Arduino and MicroPython sketches, compiles them on the phone and uploads them over USB: the sketch editor with its Compile/Upload controls and auto-indent, the on-device compiler, USB serial, ESP32 and AVR uploads on Android, the desktop Export for Android exporter and its package format, APK builds and signing, and the repository rules for the Android project. Use for any work inside MCU_Flasher_APK/ or on the desktop side of Android export."
---

# MCU Flasher Android companion (APK)

The source audit and upstream links are in
`MCU_Flasher_APK/PROPOSED APK FINDINGS AND RECOMMENDATION.md`. The Android guide
documents the workflow, build pins, and remaining qualification. Advertise
support for a combination only after its physical milestones pass.

## What it is

- A sketch workspace that compiles on the phone. The sketch editor holds the board picker (a
  floating card grouped ESP32 / ESP8266 / Arduino AVR, `sketches/BoardPickerDialog.kt`),
  **Compile** and **Upload** (`sketches/SketchEditorScreen.kt`). `compiler/` builds with arm64
  toolchains packed into the APK (`tools/prepare_toolchain.py`). Upload (editor or dialog) closes the serial monitor, compiles when no
  build matches, writes and verifies over USB or sends the application over ArduinoOTA, restarts the board
  and returns to the monitor. With the
  board connected and USB access granted, the editor's Upload starts at once.
- **Icon and logo** (owner, December 27: "Rework the MOBILE APK APP ICON AND LOGO"): the desktop family's gold bolt over a
  phone with a chip's pins, on its graphite tile. `tools/make_icon.py` draws every file from one list of shapes: the adaptive
  icon with its one-color form for themed icons, Android 7's pictures and `ic_flasher_mark` (`FlasherMark` in `ui/Glass.kt`).
  Change a shape there and run it; never edit the drawables by hand.
  Its files are named `ic_flasher*`. The `ic_launcher*` files are the first icon, unused and frozen: their paths are too
  long for old Windows updaters (see the frozen folders below).
- **Bootstrap** (`Bootstrap.kt`) opens at every start, as on the desktop, in the desktop's layout:
  header with the timer chip, Setup activity with Technical details, footer progress row. It runs
  `AppUpdater`, then installs whatever `FlashController.boardPackages()` lacks: the compilers from the
  APK, the Arduino-ESP32 core, every chip's SDK and the ESP8266 core (675 MiB to download, about 2.7 GB
  unpacked). It asks first on a metered network and checks free space. **Not now** leaves the rest to
  each board's first compile; `Esp32Platform` runs one install at a time, so the two never collide.
- **Updates** (`AppUpdater.kt`): when the `digest` of the release `latest`'s `MCU_Flasher.apk` differs
  from the installed APK's SHA-256 (hashed once per `lastUpdateTime`) and its `created_at` is later than
  that `lastUpdateTime`, Bootstrap downloads and verifies it and opens the system installer through the
  `.updates` FileProvider. A build installed with adb ahead of its release is never swapped for the older
  published APK. The installer's **Open**
  restarts the app. Debuggable and test-only builds (Android Studio) never update; an upload in
  progress skips the check.
- Each sketch keeps its firmware per board in `<sketch>/.build/<BOARD>.firmware` (`compiler/SavedBuild.kt`),
  keyed by a SHA-256 of the board, the app install (`lastUpdateTime`) and toolchain, the installed
  libraries and the compiled files. Compile and Upload reuse it across app restarts; the sketch menu's
  **Clean** deletes `.build` (the shared core archive cache stays).
- The upload dialog (`sketches/SketchUploadDialog.kt`) shows the board, the USB and Wi-Fi device lists,
  the restart status and this sketch's compile and upload log (`BuildTranscript` of `buildOutput`);
  controls scroll in at most the upper half. Expanded `GlassDialog`s draw edge to edge (`decorFitsSystemWindows = false`) with `safeDrawingPadding()`, so the keyboard never shakes the monitor. After a verified write the upload view stays for 3 s
  ("Serial monitor in N s…"), then the Serial monitor opens. `FlashController.monitorAfterUpload` ends the
  upload's USB session and reopens a plain monitor session on the same device, so **Send** reaches the board,
  and a USB line sent while no session reads the board restarts the monitor first. `FlashController.upload()` clears
  `verified`/`writtenBytes`/`uploadBytes` first, so a stopped compile never counts as a write. The Wi-Fi
  card has **Refresh** and, beside it, a compact **Manual** that opens "Add IP manually" (a card with its own IPv4 error). The monitor has
  **Clear** and, on USB, **RST**/**DTR** (`FlashController.pulse`, any MONITORING session, the post-upload
  one included): the desktop's `_run_reset_waveform`; a restart resets `BootWatch` and waits for output. Its **Serial monitor** button opens `SerialMonitorDialog`:
  device lists, status, baud menu (USB only), the log and **Send** with a line ending (None/LF/CR/CRLF,
  CRLF by default, pref `line_ending`). The board is read while either dialog is open and the device is
  free (`FlashController.setMonitorOpen`), so the restart status needs no visible log. `BootWatch` counts
  ROM boot banners: three within 30 s are a boot loop, named brownout, crash or missing firmware from the
  log text; one panic or abort is `RestartStatus.CRASHED`. The sketch menu's **Serial monitor** works only
  while a board is attached by USB or listed on Wi-Fi (`FlashState.attached`); **Secret Keys** sits beside it.
- The monitor log keeps ESC (both serial filters pass `\u001B`) and `SerialFormatting.lines`
  (`sketches/SerialFormatting.kt`, tested in `SerialFormattingTest`) draws it as the desktop does: ANSI SGR
  colors carried across lines, `ESC[2J`/`ESC[3J`/`ESC c` clear the log, OSC sequences dropped, sent lines
  (`> `) magenta, `[RST]`/`[DTR]` teal, and log levels tinted with the desktop's colors (`SerialInks`).
  http(s) and `www.` addresses, IPv4 addresses (with port and path) and `.local` names are
  `LinkAnnotation.Url` links that open in the default browser.
- Background work (`BackgroundWork.kt`, registered by `FlasherApplication`): while a compile, a library
  install, a Wi-Fi upload or an AI reply runs, `WorkService` (a `dataSync` foreground service, started only
  while the app is visible) keeps the process alive with a "running" notification. When the app is in the
  background, a finished or failed compile, upload or AI reply posts a notification (`work_results`
  channel); a stopped AI reply posts none. USB uploads keep `FlashService`. In the editor, the AI icon
  pulses while the assistant works with its sheet closed.
- Wi-Fi (`OtaNetwork.kt`, ported from the desktop's `main/core/ota_network.py`): mDNS `_arduino._tcp`
  discovery with a unicast-response question, typed IPv4 addresses, and espota uploads (UDP invitation to
  3232 or 8266, MD5 or PBKDF2-SHA256 passwords, the board connects back over TCP for 1024-byte chunks).
  Every socket is bound to the Wi-Fi `Network`. Only the application goes (ESP32 0x10000, ESP8266 0x0).
  `OtaSketch` reads `ArduinoOTA.begin()` and the sketch's password; without `begin()` Upload asks first.
  The Wi-Fi monitor reads the sketch's command server on TCP 5000, retrying every 3 s. Targeting SDK 37,
  Android 17+ needs the runtime `ACCESS_LOCAL_NETWORK` grant: until then `FlashState.localNetwork` is
  false, discovery is skipped and the Wi-Fi card offers the request, then the app's settings.
- `MainActivity` keeps the screen on while Bootstrap prepares boards, `FlashState.working` (compile,
  upload, library change) or the assistant runs.
- Compiles run up to `FlashController.compileJobs()` files at once: one per CPU core while free
  memory allows (400 MB per compiler, 512 MB kept free). GCC has no GPU path. Object files keep
  Arduino's `<source>.o` names: ESP8266's linker script places `*.cpp.o` code in flash and keeps
  `umm_malloc.cpp.o` in IRAM. The Build Console's one button is Cancel while compiling, then Close.
- The ESP32 partition table is encoded from the board's CSV as `gen_esp32part.py` does
  (`compiler/EspPartition.kt`): Arduino-ESP32 4.0.0's prebuilt `tools/partitions/default.bin` is an
  older layout without the MD5 entry. The SDK sets `CONFIG_PARTITION_TABLE_MD5`, so the bootloader starts
  the app but the app loads no partitions: `initArduino` asserts in `esp_ota_get_running_partition`
  (`it != NULL`) about 0.3 s after boot, before `setup()`. The cached core archive is keyed by a hash of the core's compile commands.
- Libraries (`sketches/ArduinoLibraryDialog.kt`, `compiler/ArduinoLibraries.kt`): Search and
  Installed tabs; rows offer Install, Update or an Installed badge; Installed has Delete, Update and
  Update all. Progress and messages sit at the footer's left (`GlassDialog(status = …)`) so nothing
  moves. One installed list serves every sketch and board (`arduino-libraries/installed.json`):
  `sources(architecture)` returns all of them, those whose `library.properties` names the board's
  architecture first. `remove` deletes the package. Any library change invalidates the compiled firmware.
  The dialog needs no board: without one the catalog lists every architecture (`ANY_ARCHITECTURE`).
  Lists from before (`installed-<architecture>.json`) are not read.
- Each open sketch has an **AI assistant** (`assistant/`, `sketches/AssistantDialog.kt`) on NVIDIA
  NIM's OpenAI-compatible API (`integrate.api.nvidia.com/v1`: streamed chat, live `/models` list,
  coding models preferred). The user pastes their own key in the app; `AssistantSettings` seals it
  with an Android Keystore AES-GCM key. Never put a key in code, assets, tests, logs or commits: the
  repository is public and an APK unpacks. Each question sends the phone skills
  (`assets/assistant/guides/*.md`, adapted from the desktop skills), the board and every tab's
  editor text, unsaved changes included. A reply's whole-file blocks (```` ```cpp file=<tab> ````)
  offer Apply: one undo step per tab (`SketchFileDocument.replaceAll`); an unclosed block never
  applies. Stop closes the connection. Replies sit in bubbles beside the app mark (`FlasherMark`); the
  title's (i) opens the disclaimer, adapted from the desktop list's, as its own card over the assistant. Under the model, **Thinking level**
  (`NimClient.thinkingLevels`, kept per model): gpt-oss `reasoning_effort`; Nemotron 3, Qwen3 (not
  coder/instruct) and GLM `chat_template_kwargs.enable_thinking` (Nemotron 3 Ultra adds
  `medium_effort`); DeepSeek V3.1+ `thinking`. Default sends nothing. Each request asks for
  `max_tokens` 16384 (`NimClient.ROOMY_OUTPUT`); a model that refuses that (400/422 naming tokens) is asked
  again with 4096, or 8192 with a chosen level. `NimClient.chat` returns `finish_reason`; on `length`
  `askAssistant` continues the reply up to `SketchAssistant.MAX_CONTINUATIONS` times (`CONTINUE_PROMPT`, or
  `ANSWER_NOW_NOTE` when it ran out while thinking), so a long thought or half-written edit never waits for
  the user to send "Continue"; a reply still cut inside a block names the file in the status. The chat
  compacts at 400k tokens (`COMPACT_AT_TOKENS`). The chat list and the thinking box follow the newest line
  only while the user is at the end (`follow`); scrolled up, the bottom-up list shifts by each growth of the
  newest row (`requestScrollToItem`) so the text being read stays put. When the user's question asks to
  install, download or for a library, a reply's ```` ```library ```` block (`NAME[@VERSION]`, NAME a Library
  Manager name or one of its headers, `LibraryCatalog.release`) is installed through
  `FlashController.installLibrariesFor`, refused while a build runs, with close names suggested
  (`searchArduinoLibraries`); the result is the reply's note. An install that can't start says so instead of repeating the last install's message.
- AI conversation IDs (`assistant/ConversationId.kt`): a conversation is saved under `mc-flshr-AI-` and 16 random capital letters and
  digits, `<id>.json`. One from before January 2027 keeps its file name (its AI edits name it) and shows an ID worked out from that
  name (`ConversationId.of`), always the same. `askAssistant` looks for IDs in the user's text (any case) and finds each in every
  sketch of the account (`AssistantHistory.find`); an unknown one keeps the message in the box and says so. What the named
  conversation holds (summary, newest messages, text of its files, 240,000 characters at most: `SketchAssistant.continuing`) goes
  into the chat right after the user's message as a `CONTINUED_ROLE` message, which rides in the system prompt like a summary and is
  folded into the next compaction. Its own pictures do not come along.
- AI attachments (`assistant/ChatFiles.kt`, `ChatFileReader.kt`, `PdfText.kt`, `sketches/ChatFileViews.kt`): at most 10 files and
  under 50 MB together per message, from the document picker, the photo picker, the clipboard or a paste into the message box
  (`contentReceiver`, which needs the `TextFieldState` text field). Only what the model gets is kept, in `<conversation>.files/` beside
  the conversation: a picture as an upright JPEG of at most 1568 px and 134 KB without EXIF, or text (UTF-8, UTF-16,
  Windows-1252; PDF through the app's own reader, which refuses protected files and scans), 120,000 characters a file and 240,000 a
  message. `ChatFiles.hideSecrets` puts the key's name in place of every Local and Global Secret Key value found in a text.
  `NimClient.readsPictures` knows picture models by name, because NVIDIA's list does not say: add new families there. A model that
  refuses pictures (`PicturesRefused`) is asked again with as many as it says it takes, or none, and the reply's note says so. To
  check the PDF reader on a real file run `PdfTextTest` with `MCU_FLASHER_PDF=<file>` and compare `<file>.app.txt` with `pdftotext`.
- AI and Flavour: `FlashController.flavourForAssistant` lists the selected board's menus (`- ID (Title): current, default; choices id=label`, supported choices only) for `SketchAssistant.systemPrompt(flavour =)`. When the question is about options (`flavourAsk`), a reply's ```` ```flavour ```` block (`MENU=CHOICE` lines, or `restore`) becomes a `FlavourRequest` that `FlashController.applyFlavourRequest` applies as the Flavour dialog does (restore first, ids or titles/labels, case ignored); the result is the reply's note. Skill: `assets/assistant/guides/7-flavour.md`.
- AI edit previews (`AiEditsCard.ChangePreview`): `AiRevert.diff` marks removed lines `-` (red), lines that take a removed line's place `~` (blue, shown as `±`) and lines beyond them `+` (green), light colors on a 0.22 tint (`diffInk`).
- No firmware package import: the user had the USB flasher's package flow removed (2026-12-06).
  Desktop Export for Android still writes the format below; its reader survives only in the unit
  tests (`app/src/test/.../FirmwareArchive.kt`).
- Boards (`compiler/SketchBoard.kt`): ESP32, ESP32-C2/C3/C5/C6/H2/P4/S2/S3 Dev Module, NodeMCU 1.0
  and 0.9 (ESP8266), Arduino Uno, UNO Mini, Nano, Duemilanove and Pro Mini. Bootstrap downloads each
  ESP32 chip's SDK (or the chip's first build does); ESP32-C2 has no prebuilt SDK for Arduino-ESP32 4.0.0, so it stops
  with a message (`fixtures`' `c2-sdk` lib-builder attempt failed on IDF patches). None is
  physically qualified yet. A board in the desktop catalog says nothing about Android.
- Sketches follow the desktop's layout (`sketches/SketchLayout.kt`): the main file in the root, either
  `<folder>.ino` (Arduino C++), `<folder>.c` with `int main(void)` (Arduino C) or `<folder>.S` with
  `.global main` (PLC), beside notes (`.txt`, `.md`); helpers in `src/h`, `src/hpp`, `src/cpp`, `src/c` and
  `src/S`; the Web Bundle in `data/`. `SketchStore.open` moves root helpers into their `src/` folder and
  rewrites quoted includes, as the desktop's organize does, and an unedited Cloud copy stays unedited.
  One tab each, the main file first. `SketchDocument.files` holds one `SketchFileDocument` per tab;
  switching tabs swaps the Sora `Content` in the one editor. Save writes every changed file or none
  (`SketchStore.save`). The compiler joins the `.ino` files in tab order and builds each `.c`/`.cpp`/`.S`
  beside the headers. Tabs are only `SketchLayout.isTab` types (.ino .h .hpp .c .cpp .S .html .css .js .txt
  .md, root `AGENTS.md` excluded); other files ride in `SketchDocument.assets` and are saved and pushed
  untouched, and compiled ones among them (.cc .cxx .hh .hxx) still go into `buildFiles`. Each tab carries a `FileTypeBadge`; a `.md` tab has Preview/Edit over the editor
  (`ChatMarkdown`). Root files an older app saved under flat Cloud names (`src~cpp~X.cpp`, no `.txt`) are read
  and moved to their path on open (`SketchLayout.flatNamePath`). A sketch with both an `.ino` main and a `.c` main (`SketchDocument.duplicateMain`)
  does not compile: both tab names show bold red until one is deleted. PLC sketches build only for AVR
  boards (Uno, Nano, Mega).
- **New Sketch** offers four languages like the desktop's Ghost Sketch: Arduino C (`.c`, avr/io.h and main),
  Arduino C++ (`.ino`, setup/loop), PLC (`.S`) and MicroPython (always `main.py`), with the
  desktop's templates (`SketchKind`), plus optional extra files. For a `.c` main the AI assistant keeps everything 100% C, with no C++
  dependencies (`assets/assistant/guides/5-arduino-c.md`); `6-plc-assembly.md` covers PLC sketches and `8-micropython.md` MicroPython ones.
- Sign-in's **Forgot password?** (`SketchViewModel.resetPassword`) sends Firebase's reset email and, as on the desktop,
  gives the same answer whether or not an account uses the address.
- **Secret Keys** (`SecretKeysDialog.kt`, `SecretKeyStore`) keeps the desktop's sketch and global keys,
  sealed with the Android Keystore. Local and Global have **Add from Cloud** once Cloud Keys are open, as on the
  desktop: `CloudKeyPicker` lists Cloud Keys by name and type (never values; a search field past six),
  copies the picked one with its type, and asks before replacing a key of the same name. A key set for both
  is the sketch's own here; Main and Lite let the user choose Local or Global.
- The app's agent notes (`SketchLayout.isAppNote`: root `AGENTS.md`, `OPENCODE.md`) are for AI agents only:
  never a tab, never found by the library or editor search (`SketchStore.searchableFiles`), and never in Cloud
  (`CloudSketchClient` leaves them out of a push or upload, the link hashes ignore them, and a pull keeps the
  phone's copy).
- Cloud stores each file under the desktop's flat names: root files as they are, `src/h/x.h` as
  `src~h~x.h.txt`, `data/x` as `data~x.txt` (`data.b64~` for binary files), a root `.md` as
  `note~README.md.txt`; `%` and `~` in names escape to `%25` and `%7E`. `CloudSketchClient` maps them back
  to real paths on Pull.
- A Cloud sketch has one local copy, linked by `.cloud` (id, revision, file hashes) in its folder:
  opening it again reuses that copy, an unedited copy takes a newer revision in place, and copies older
  versions made (`Name_2`, `Name_3`) with identical files collapse into it.
- **Files & Cloud** (`sketches/SketchFilesDialog.kt`, editor menu and Files button) replaces Save to
  Cloud: add, rename and delete files (`sketchFileName`: .ino .c .cpp .h .hpp .S .txt .md and `data/`
  files; renaming the main file renames the sketch and its folder, keeping the AI chat), then
  **Push**/**Pull**. Push follows the
  desktop's `push_project`: ETag-guarded PUT (`If-Match`), refused when the Cloud revision moved ("Pull it
  before pushing again"), nothing written when the files match, at most 20 revisions and 16 MiB, older
  ones pruned. A deleted Cloud sketch (`CloudSketchDeleted`) unlinks the copy; the next Push makes a new one.
  Confirmations and file names open as nested cards.
- **Shared Sketch** (`sketches/SharedSketches.kt`, `sketches/SharedSketchDialogs.kt`) is the desktop's
  `main/core/shared_sketches.py`: IDs `mc-flshr-sktch-` and eight characters. The button sits beside New sketch;
  **Share** in Files & Cloud makes, copies and stops IDs for the revision that Cloud holds. The published rules count
  uses and keep the limit, never this app: a use is one PATCH of `used` and the account's claim, and `files` opens for
  two minutes after it. `SketchSession.sharedClaims` keeps that claim, so a download that broke off takes no second
  use. The copy is a new local sketch without a `.cloud` link. IDs of MCU Simulator projects (`mc-flshr-simul-`) are
  sent to the desktop. Verify with `SharedSketchesTest`.
- The Cloud list shows sketches Android can open (`CloudSketchClient.entries`): Standard Arduino (a root `.ino`
  or `.c`), PLC (a root `.S`) and MicroPython (a root `main.py`), tagged by the desktop's rule (`kindOf`). A new
  sketch's name and the 100-sketch limit count the others too.
- The library: the refresh icon itself turns while Cloud loads, **Recent** has **Clear** (the list only),
  a right-to-left swipe on a **Sketches** row shows **Clean** (yellow, deletes `.build`) and **Delete**
  (red), and a cloud mark labels sketches linked to Cloud. The library and editor tabs are liquid glass
  (`GlassTabs`, `Modifier.liquidGlass`).
- Layout: the editor's controls are 40 dp (`LocalMinimumInteractiveComponentSize`, `GlassButton(compact)`,
  `GlassIconButton(size)`), a long sketch name slides (`basicMarquee`), and `GlassSpinner` (Glass.kt) is the
  only progress mark. The library header (title, Recent/Sketch/Cloud tabs) stays put while the list
  scrolls in its own rounded container.
- The editor is Sora Editor's `CodeEditor` in an `AndroidView` (`sketches/SketchCodeEditor.kt`,
  tested in `SketchCodeEditorTest`). Each `SketchFileDocument.content`, a Sora `Content`, keeps the text,
  cursor and undo history across rotation and mirrors into `source` for Compose. Enter keeps the
  indent and adds a level after `{`, `{|}` splits around an indented line, a `}` typed on a blank
  line moves back a level, and Tab (`indentOrCommitTab`) inserts four spaces or indents lines.
  `CppHighlighting.spans` turns Prism4j tokens into Sora spans; `grammarFor` picks `sketch-cpp` for
  `.ino .cpp .h .hpp`, `sketch-c` for `.c`, `avrasm` for `.S` (all built in `SketchGrammar`'s locator: C/C++
  add `sketch-type` and `sketch-constant` tokens for C/Arduino types and ALL_CAPS registers; `avrasm` colors
  comments, `#` directives, `.` directives, labels, mnemonics, registers and numbers), Python for `.py`,
  markup for `.html`, CSS, JavaScript, JSON and Markdown, and none for `.txt`. Colors are `SyntaxInk` slots
  (Sora color ids 300+, set by `sketchColors()`): MCU files take the desktop editor's `arduinoDark` palette
  (Arduino IDE 2: keywords and types teal, control flow and AVR branches pink by keyword text, calls and labels
  orange, values, constants and registers pale cyan, directives blue); web, JSON, Python and Markdown take VS
  Code Dark+. The locator adds numbers and #hex colors to CSS and names, values and calls inside `#define`.
- MicroPython sketches (since December 22) are for ESP32 and ESP8266 boards over USB; see **MicroPython** below. Export for
  Android stays disabled for them (`android_export_available`). WebREPL uploads, custom firmware builds, erasing a
  board and the Raspberry Pi Pico are not on Android.

## MicroPython

- A sketch is `main.py`, an optional `boot.py` and modules in the root, and `data/` (`SketchLayout.isPythonMain`,
  `SketchDocument.pythonSketch`). A `.py` file in an Arduino sketch stays a carried file.
- Compile (`compiler/MicroPythonProgram.kt`) runs `libmpy_cross.so` on each root `.py` for its syntax only and builds the
  file list in upload order: `data/`, `secret_keys.py`, modules, `boot.py`, `main.py`. `tools/prepare_mpy_cross.py`
  (Gradle `prepareMpyCross`) builds that checker from `installers/micropython-1.29.0.tar.xz` with the NDK. It has its
  own stamp: a change to `prepare_toolchain.py` makes every phone unpack the Arduino compilers again.
- Firmware (`compiler/MicroPythonFirmware.kt`) is the desktop's ready-made set, pinned by size and SHA-256. Its table
  copies `_FIRMWARE_ASSETS` in `src/modules/micropython_tools.py`: change both together. Bootstrap downloads every
  board's (about 23 MB). An ESP8266 image goes out with its flash size patched to 4 MB.
- Upload (`FlashController.uploadProgram`, `MicroPythonRepl.kt`) opens the raw REPL at 115200, writes each file beside its
  target as `/.mcu-upload-N`, compares a SHA-256 made on the board and renames them all at the end. No answer within
  about 20 s (`NoRepl`), or the wrong PSRAM build on an ESP32-S3 (`WrongBuild`), writes the firmware once and tries
  again. A transfer that stalls after the board answered never rewrites the firmware.
- `stop()` sends Ctrl+C 25 times, 4 ms apart, in each round: a sketch whose bare `except:` catches the first one is
  stopped by the next while it still handles that one. After the raw REPL's banner it waits for 100 ms of silence,
  because a board that was still starting answers every earlier round too.
- MicroPython's own USB on an S2, S3 or P4 (`303A:4001`, `UsbBridge.micropythonUsb`) sends only while DTR is on and cannot
  be reset into the bootloader by the phone: the user holds BOOT and presses EN, and grants access to the new device.
- The loader (`cpp/android_port.c`) takes four Arduino images, three MicroPython ones or one for an ESP8266. It reads the
  flash size from the image header (a power of two from 2 MiB) and checks an ESP32-P4's silicon range.
- Checked without a phone on 2026-12-22: Espressif's QEMU (classic ESP32) with the real 1.29.0 firmware, the phone's
  loader and `MicroPythonRepl` wrote the firmware, uploaded over a running sketch and over sketches that catch Ctrl+C.
  QEMU cannot run the loader's stub or the ESP32-S3's USB. No real board has been tried.
- Tests: `MicroPythonReplTest` (a fake board that speaks the raw REPL), `MicroPythonProgramTest`, `SecretKeysTest`.

## Project today

- `MCU_Flasher_APK/` owns the Compose activity, sketch workspace, on-device
  compiler, USB worker, connected-device service, and CMake/JNI adapter. Namespace and
  application ID are `com.platformio.mcuflasher`.
- `minSdk 24`, the plan's minimum. Toolchain versions live in
  `gradle/wrapper/gradle-wrapper.properties`, `gradle/libs.versions.toml` and `app/build.gradle.kts`.
- Build with `./gradlew :app:assembleDebug` and verify with
  `:app:testDebugUnitTest :app:lintDebug --warning-mode=all`. `:app:assembleRelease` builds the
  minified APK that the release `latest` ships as `MCU_Flasher.apk`, signed with this machine's
  debug key (`signingConfigs.debug`, `~/.android/debug.keystore`): an update installs over an
  earlier APK only with the same key, so keep that file. Check that every JNI callback keeps its
  name in `app/build/outputs/mapping/release/mapping.txt` (`EspSerialTransport` is `@Keep`).
  Keep `local.properties` local.
- `.fixtures/` (git-ignored, here since the user had Codex's separate workspace moved in) holds
  x86-64 builds of the APK's compilers in the phone's layout (`espressif/toolchain`), the cores and
  each chip's SDK. `MCU_FLASHER_HOST_FIXTURES=<.fixtures> ./gradlew :app:testDebugUnitTest --tests
  '*HostBoardBuildTest' --rerun` compiles a multi-file sketch for every board with them, on every
  core unless `MCU_FLASHER_HOST_JOBS` says otherwise (8 at once: 49 s; one at a time: 165 s).
- Install on the owner's test phone fresh, as the user asked (2026-12-07): every new build
  opens at login with all app data deleted (`adb uninstall com.platformio.mcuflasher`, then
  `adb install`; or `adb shell pm clear com.platformio.mcuflasher`). Builds are signed with
  `~/.android/debug.keystore`. The user also runs the release variant from Android Studio (test-only,
  not debuggable, so no `run-as`; the updater leaves it alone). Back up the phone's sketches before a fresh install
  (`run-as com.platformio.mcuflasher tar cf - no_backup/sketches` into `.fixtures/phone-backup/`).
  The auto-mode classifier refused `pm clear`: give the user the `!` command instead.
- Pin the latest compatible stable tools together. Verify the wrapper and
  native dependency checksums and rerun the host and physical gates on upgrades.

## Stack (candidate pins: record the exact versions with each hardware result)

| Layer | Choice |
| --- | --- |
| UI | Kotlin, Jetpack Compose, Material 3, AndroidX ViewModel, Sora Editor 0.24.7 (`io.github.rosemoe:editor`). One compact flow: edit a sketch, pick the board, compile, upload, read serial. Show the current phase and a recovery message. |
| Device | Kotlin coroutines, `UsbManager`, `usb-serial-for-android` 3.12.0 (CP210x first; it also drives CH34x, FTDI and CDC ACM), the Storage Access Framework picker. |
| Flash engine | Espressif `esp-serial-flasher` v2.1.0 in C through NDK, CMake and JNI, built with its `USER_DEFINED` port implementing `esp_loader_port_ops_t`. |
| Desktop producer | The shipping Python app (PlatformIO, ESP-IDF), writing a ZIP with a JSON manifest. |

- Minimum Android 7.0 (API 24), the JNI library included. API 23 would need its own dependency set
  and qualification.
- The first APK packages `arm64-v8a`. Check ELF LOAD segments and APK entry
  alignment for 16 KiB native pages.
- Licenses: the repository and usb-serial-for-android are MIT; esp-serial-flasher is Apache 2.0 and
  its bundled stubs carry their own notices; Sora Editor is LGPL 2.1 or later, so keep this source
  and its build public for rebuilding with a modified Sora. Keep all of them in `assets/licenses/`.

## Firmware package v1

- The APK no longer reads packages. Desktop Export for Android writes this format and the
  test-only reader checks it.
- A ZIP such as `Blink.mcu-firmware.zip`: a versioned `manifest.json` and one file per image.
- Manifest: format version and type (`esp-serial` selects an app-owned adapter); target (PlatformIO
  platform, board and framework, expected chip and flash size); provenance (builder and framework
  versions, build ID, short label); flash plan (write strategy, final flash header settings, and
  ordered images, each with role, package-relative name, offset, byte count and SHA-256 of the exact
  bytes to write); reset and verification profile. Connection speed and monitor baud are settings,
  not package fields.
- Keep images separate with their original gaps. No padded merged binary: it erases gaps the
  recipe leaves alone. No whole-chip erase in v1.
- A package never holds machine paths, settings, source files or credentials.

## Importer: the trust boundary

- Accept a bounded archive. Reject absolute, `..`, duplicate, undeclared or extra names. Enforce
  size limits while streaming. Verify every SHA-256. Check that image and erase ranges do not
  overlap. Compare the whole plan with an allowed board profile before any write. Refuse unknown
  versions, types and profiles.
- Copy accepted bytes into app-private storage and flash only from that copy.
- SHA-256 proves consistency, not origin: add a publisher signature before packages are distributed
  remotely.

## USB and flashing

- Require `android.hardware.usb.host` in the manifest and at runtime. Connect
  through an OTG adapter or a USB data cable. List every one-port CDC ACM (CH343 `1A86:55D3`,
  CH9102, native USB, the Uno's 16U2), CH34x, CP210x, FTDI and PL2303 device for every board, choose
  a lone device for the user, request permission for the chosen attachment, and recheck the live grant.
- One owner for the serial port and one operation worker off the main thread, held outside Compose
  so a recreated screen rebinds to the progress. Flashing in the background needs a user-started
  `connectedDevice` foreground service with a visible notification.
- Connect at 115200 baud, 8N1, no flow control. The loader's `enter_bootloader` calls
  `EspSerialTransport.enterBootloader`: esptool's classic DTR/RTS reset (50 ms, then 550 ms on the
  next attempt) or its USB-Serial/JTAG sequence for `303A:1001`, three connect attempts in all. After
  the verified write, `hardReset` pulses RTS so the sketch runs. Boards without the auto-reset wiring
  still need BOOT held while EN is pressed; the timeout message says so. Not yet bench-qualified.
- Identify the chip before supplying the ESP32 RAM stub. Detect 4 MiB before
  any flash-start operation. The v2.1.0 patch retains a successful JEDEC
  result in the loader so later writes cannot fall back to a default size.
- Serial reads can come back short, and a zero timeout waits forever. Use buffered exact-length
  reads with a monotonic deadline, and turn an expired deadline, a detach or a partial write into a
  clear result. Check 4-byte alignment of every offset and length. Pause the monitor reader while
  writing. In v2.1.0, `esp_loader_flash_finish()` checks the on-device MD5 of each image.
- After the write, move the same USB session to passive monitoring: set the monitor baud and purge
  input before the restart pulse so the first boot lines are kept. Report a verified write, a reset
  failure and missing boot output separately (the C reset call returns `void`).
- Persist an attempt marker before the first mutating operation. After process death or an unplug,
  show the attempt as interrupted, drop the stale connection, and require new permission and an
  explicit Flash.

## Desktop exporter (Main)

- **Export for Android** waits for the editor's acknowledged save, captures the exact board,
  framework and source revision, and runs on the existing background operation path
  (`main/qt/toolbar.py`, `main/web_bridge.py`). It needs a verified build and works with the port
  unplugged.
- The post-build hook records resolved esptool flags, extras, and application
  address using the invocation's token. `main/core/android_export.py` verifies
  parity with the direct esptool path and binds the plan and external image
  hashes to the compile receipt. Refuse stale, missing or incompatible inputs.
- Hold the package reader lease and a stable build snapshot while copying, hash the bytes actually
  copied, write a temporary archive beside the destination and publish it with
  an exclusive atomic rename. Preserve an existing destination.

## Repository rules

- The app lives only in `MCU_Flasher_APK/`, tracked again since the user called it ready
  (2026-12-07). The release `latest` ships it as `MCU_Flasher.apk` beside the desktop
  `MCU_Flasher.zip`. As a developer root (`DEVELOPER_ROOTS` in `direct/build_release.py`,
  `DEVELOPMENT_ROOTS` in `src/modules/application_sources.py`) it stays out of the desktop ZIP and
  Bootstrap copies. Main's Export for Android stays hidden (`ANDROID_EXPORT_VISIBLE` in
  `main/qt/toolbar.py`): the app compiles sketches itself and reads no firmware package. Work on it
  only in this folder, never in a separate copy.
- Never commit APKs, app bundles, keystores or signing passwords, `local.properties`, `.gradle/`,
  `.kotlin/`, `build/`, `.fixtures/` or the generated toolchains (`.toolchain-cache/`,
  `app/src/main/jniLibs/`, `app/src/main/assets/toolchain/`).
- The root `.gitignore` drops every `test/` folder (`MCU_Flasher_APK/.gitignore` re-includes
  `app/src/test/`) and every `*.bin`: add an exception before committing firmware fixtures.
  `gradlew.bat` keeps CRLF through `MCU_Flasher_APK/.gitattributes`. This checkout has
  `core.fileMode=false`, so a new script needs `git update-index --chmod=+x`.
- Edit the sources in `app/src/main/kotlin`, `app/src/test/kotlin` and `assets/assistant/guides`. The folders
  `app/src/main/java`, `app/src/test/java` and `assets/assistant/skills` are frozen copies that nothing compiles or
  reads. Never change or delete a file there, and never add `export-ignore` for this folder: Windows copies of the
  desktop app with an updater from before 2026-12-23 stop updating when an existing file with a path that long
  changes or goes. The same goes for every other path of more than 55 characters that commit 906fd4f already had, such
  as the first icon under `app/src/main/res`: put new content into a new file. `direct/verify_release_sources.py`
  checks it. The owner decides when they can be deleted.
- Automated checks never open an emulator or a window on the user's desktop.
- Commits carry no AI co-author or "Generated with" lines.
- This skill has two identical copies, `.agents/skills/mcu-flasher-apk/SKILL.md` and
  `MCU_Flasher_APK/.agents/skills/mcu-flasher-apk/SKILL.md`. Change both.

## Milestones: each passes only with its evidence

1. **USB prototype.** A debug APK enumerates the CP210x, gets permission and identifies the ESP32 chip
   and flash size in download mode. Denied permission and a detach before writing leave the UI usable.
2. **Exporter and importer.** A real desktop build's package matches the resolved desktop upload plan,
   the application offset and final bytes included (`direct/verify_upload_images.py`). Feed its
   retained ZIP to Android unit tests using `MCU_FLASHER_VERIFY_ANDROID_PACKAGE`. Cover
   changed source and target, absent or altered framework images, an existing destination, malformed
   archives, bad digests, overlapping erase ranges and unsupported versions or profiles.
3. **Physical write, verify, recovery.** The expected build ID appears in the boot log after a verified
   write and restart. Exercise wrong chip, detach before and during writing, permission restoration,
   manual recovery and retry on an expendable board, plus UI recreation and a force-stop mid-session.
4. **Release APK.** Sign it, run `apksigner verify --print-certs` and
   `apkanalyzer manifest min-sdk app-release.apk`, and repeat the physical flow with that artifact.

For each advertised combination record: APK digest and signing certificate, source revision,
Android version and ABI, phone model, board revision and chip, bridge VID/PID, cable and power
setup, package digest, per-image verification result, observed boot marker and the
interrupted-flash recovery result.

## Flavour (board options per sketch)

- `compiler/SketchFlavour.kt` parses the installed core's `boards.txt` (`Esp32Platform.coreFolder`, or the toolchain's `avr-core`) for the selected board. Each menu's default is the option named in the board's fqbn (Nano `cpu=atmega328`) or the one that matches `SketchBoard`'s own values (ESP32 Upload Speed 460800, not Arduino's first 921600).
- Choices live in the sketch folder's `.flavour` (`<BOARD>.<menu>=<option>` lines), kept across a Cloud update by `SketchStore.replaceLocal`. `SketchFlavour.tuning()` gives a `BoardTuning`: CPU Hz, upload baud, application limit, a tuned `EspBoardProfile` (partitions, flash size, boot and flash mode, PSRAM type or memory type) and `-D` macros that `Recipe` applies with `BoardTuning.applyTo`. Anything else (erase, flash frequencies, lwIP, MCU changes, custom partitions) is listed as not on Android and refused.
- `CompiledSketch.tuning` carries the choices: `matches()` and `SavedBuild.fingerprint` include them, and uploads use its baud, limit and flash size. The editor menu's **Flavour** opens `sketches/FlavourDialog.kt` with **Restore to default**.
- Tests: `SketchFlavourTest`; `HostBoardBuildTest.aSketchsFlavourReachesTheEsp32S3Build` builds an ESP32-S3 sketch with a Flavour when `MCU_FLASHER_HOST_FIXTURES` is set.
