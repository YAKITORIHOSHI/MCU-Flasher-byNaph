---
name: mcu-flasher-apk
description: "Android app in MCU_Flasher_APK/ (Kotlin, Jetpack Compose) that edits Arduino sketches, compiles them on the phone and uploads them over USB: the sketch editor with its Compile/Upload controls and auto-indent, the on-device compiler, USB serial, ESP32 and AVR uploads on Android, the desktop Export for Android exporter and its package format, APK builds and signing, and the repository rules for the Android project. Use for any work inside MCU_Flasher_APK/ or on the desktop side of Android export."
---

# MCU Flasher Android companion (APK)

The source audit and upstream links are in
`MCU_Flasher_APK/PROPOSED APK FINDINGS AND RECOMMENDATION.md`. The Android guide
documents the workflow, build pins, and remaining qualification. Advertise
support for a combination only after its physical milestones pass.

## What it is

- A sketch workspace that compiles on the phone. The sketch editor holds the board picker,
  **Compile** and **Upload** (`sketches/SketchEditorScreen.kt`). `compiler/` builds with arm64
  toolchains packed into the APK (`tools/prepare_toolchain.py`); the first ESP32 build downloads
  the pinned Arduino-ESP32 core. Upload writes and verifies over USB, then opens the monitor.
- No firmware package import: the user had the USB flasher's package flow removed (2026-12-06).
  Desktop Export for Android still writes the format below; its reader survives only in the unit
  tests (`app/src/test/.../FirmwareArchive.kt`).
- Boards (`SketchBoard`): ESP32 Dev Module behind a CP210x `10C4:EA60` (manual BOOT/EN, 460800
  upload), Arduino Uno and Nano (new bootloader) through CDC ACM, CH34x, CP210x or FTDI at 115200.
  None is physically qualified yet. A board in the desktop catalog says nothing about Android.
- The editor is Sora Editor's `CodeEditor` in an `AndroidView` (`sketches/SketchCodeEditor.kt`,
  tested in `SketchCodeEditorTest`). `SketchDocument.content`, a Sora `Content`, keeps the text,
  cursor and undo history across rotation and mirrors into `source` for Compose. Enter keeps the
  indent and adds a level after `{`, `{|}` splits around an indented line, a `}` typed on a blank
  line moves back a level, and Tab (`indentOrCommitTab`) inserts four spaces or indents lines.
  `CppHighlighting.spans` turns Prism4j's C++ tokens into Sora spans.
- Arduino C++ only. MicroPython (interpreter firmware or `.py` sketches) is out of scope for the
  APK; Export for Android stays disabled for MicroPython sketches (`android_export_available`).

## Project today

- `MCU_Flasher_APK/` owns the Compose activity, sketch workspace, on-device
  compiler, USB worker, connected-device service, and CMake/JNI adapter. Namespace and
  application ID are `com.platformio.mcuflasher`.
- `minSdk 24`, the plan's minimum. Toolchain versions live in
  `gradle/wrapper/gradle-wrapper.properties`, `gradle/libs.versions.toml` and `app/build.gradle.kts`.
- Build with `./gradlew :app:assembleDebug` and verify with
  `:app:testDebugUnitTest :app:lintDebug --warning-mode=all`. The release
  APK and AAB are unsigned until signed with release credentials.
  Keep `local.properties` local.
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
  through an OTG adapter or a USB data cable. Enumerate CP210x `10C4:EA60`,
  request permission for the chosen attachment, and recheck the live grant.
- One owner for the serial port and one operation worker off the main thread, held outside Compose
  so a recreated screen rebinds to the progress. Flashing in the background needs a user-started
  `connectedDevice` foreground service with a visible notification.
- Prototype with manual BOOT/EN at 115200 baud, 8N1, no flow control. Automatic DTR/RTS reset comes
  only after it passes on the bench.
- Identify the chip before supplying the ESP32 RAM stub. Detect 4 MiB before
  any flash-start operation. The v2.1.0 patch retains a successful JEDEC
  result in the loader so later writes cannot fall back to a default size.
- Serial reads can come back short, and a zero timeout waits forever. Use buffered exact-length
  reads with a monotonic deadline, and turn an expired deadline, a detach or a partial write into a
  clear result. Check 4-byte alignment of every offset and length. Pause the monitor reader while
  writing. In v2.1.0, `esp_loader_flash_finish()` checks the on-device MD5 of each image.
- After the write, move the same USB session to passive monitoring. With manual reset, start the
  monitor before asking the user to reset. Report a verified write, a reset failure and missing
  boot output separately (the C reset call returns `void`).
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

- The app lives only in `MCU_Flasher_APK/`. As a developer root (`DEVELOPER_ROOTS` in
  `direct/build_release.py`, `DEVELOPMENT_ROOTS` in `src/modules/application_sources.py`) it stays
  out of the release ZIP and Bootstrap copies. The source updater (`src/modules/app_update.py`)
  still delivers it to installs that update from GitHub, like `desktop/`.
- Never commit APKs, app bundles, keystores or signing passwords, `local.properties`, `.gradle/` or
  `build/`.
- The root `.gitignore` drops every `test/` folder (`MCU_Flasher_APK/.gitignore` re-includes
  `app/src/test/`) and every `*.bin`: add an exception before committing firmware fixtures.
  `gradlew.bat` keeps CRLF through `MCU_Flasher_APK/.gitattributes`. This checkout has
  `core.fileMode=false`, so a new script needs `git update-index --chmod=+x`.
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
