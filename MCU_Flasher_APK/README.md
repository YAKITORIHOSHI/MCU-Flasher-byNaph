# MCU Flasher for Android

MCU Flasher for Android edits Arduino sketches (C++, C and AVR assembly), compiles them on the phone, uploads them over USB or Wi-Fi (ArduinoOTA), and shows serial output. It also edits MicroPython sketches and uploads them over USB.

## Sketch workspace

Sign in or create an account with email and password. **Forgot password?** emails a link that sets a new one. The Firebase project for `app/google-services.json` needs the Email/Password provider enabled in [Firebase Authentication](https://firebase.google.com/docs/auth/android/password-auth#before_you_begin).

**Recent** shows the most recently opened sketches, and **Clear** empties that list without deleting any sketch. **Sketches** lists every saved sketch for the signed-in account on this device. Swipe a sketch from right to left for **Clean** (yellow, deletes its saved builds) and **Delete** (red). A cloud mark shows which sketches came from Cloud.

Tap **+**, enter a name and choose the language:

- **Arduino C (.c):** creates `Blink_LED/Blink_LED.c` with `#include <avr/io.h>` and `int main(void)`. The AI assistant keeps such sketches 100% C, with no C++ dependencies.
- **Arduino C++ (.ino):** `Blink LED` creates `Blink_LED/Blink_LED.ino` with `void setup()` and `void loop()`.
- **PLC (.S):** creates `Blink_LED/Blink_LED.S`, AVR assembly with `.global main`. PLC sketches build for AVR boards (Uno, Nano, Mega).
- **MicroPython:** creates `Blink_LED/main.py`. MicroPython sketches run on ESP32 and ESP8266 boards.

New Sketch can also add extra files at once, such as headers, C++ files or a Web Bundle. Use **Save** to keep edits and the curved arrows to undo or redo them.

A sketch uses the desktop's layout: the main file and notes (`.txt`, `.md`) in its folder, helper files in `src/h`, `src/hpp`, `src/cpp`, `src/c` and `src/S`, and the Web Bundle in `data/`. Opening an older sketch moves its helper files into `src/` and updates its `#include` lines. A MicroPython sketch keeps `main.py`, an optional `boot.py` and its own modules (`.py`) in its folder, and every other file in `data/`. A sketch with both a main `.ino` and a `.c` that has its own `main()` will not compile: both tab names turn bold red until you delete one.

The editor shows `.ino`, `.h`, `.hpp`, `.c`, `.cpp`, `.S`, `.py`, `.html`, `.css`, `.js`, `.txt` and `.md` files as tabs, each with a small file-type mark. Other files, such as `.json` in `data/` and the `AGENTS.md` that MCU Flasher writes for AI agents, stay with the sketch but are not tabs. `.json` and other sketch files go to Cloud; `AGENTS.md` never does, and no search lists it: it is for the AI only. A `.md` tab has **Preview** to show its rendered Markdown and **Edit** to go back to the text.

**Cloud** lists the Standard Arduino, PLC and MicroPython sketches from the same Firebase account as desktop MCU Flasher; tap one to open its local copy. In the editor, **Files & Cloud** adds, renames and deletes the sketch's files and pushes or pulls it: Push adds the next Cloud revision and is refused when the Cloud copy changed since the last pull. **Share** there makes an ID for the sketch that Cloud holds: for a number of uses, or permanent. Someone else enters it under **Shared Sketch**, beside **New sketch**, and gets a copy of their own in Sketches. **+** on the file tabs adds `.ino`, `.c`, `.cpp`, `.h`, `.hpp`, `.S`, `.md` or `.txt` files; in a MicroPython sketch it adds `.py`, `.md` or `.txt` files.

The editor indents like an IDE. **Enter** keeps the line's indent and adds a level after `{` (in Python after `:`, `(`, `[` and `{`), and a `}` typed on a blank line moves back a level. **Tab** inserts four spaces, or indents every selected line.

The editor is [Sora Editor](https://github.com/Rosemoe/sora-editor), with line numbers, pinch zoom and undo history. [Prism4j](https://github.com/noties/Prism4j) colors every tab locally while the sketch stays plain UTF-8 on disk. MCU files (`.ino`, `.c`, `.cpp`, `.h`, `.hpp`, `.S`) take Arduino IDE 2's dark colors, as the desktop editor does: types and keywords teal, `if`/`for`/`return` and AVR jumps pink, calls orange, values and constants pale cyan, `#include`/`#define` and `.global` blue. HTML, CSS, JavaScript, JSON, Python and Markdown take VS Code's Dark+ colors. `.txt` stays plain.

## Start and updates

Every start opens Bootstrap. It checks the GitHub release `latest` for a newer `MCU_Flasher.apk`, then prepares the Arduino compilers and every board package: the Arduino-ESP32 4.0.0 core, each ESP32 chip's SDK, the ESP8266 core and MicroPython's firmware for the ESP boards. The first start downloads about 720 MB and uses about 2.7 GB of storage. On a metered network Bootstrap asks first. **Not now** opens the workspace early, and a board's first compile then downloads what it needs.

When the release carries a newer APK, Bootstrap downloads it, verifies its SHA-256 and opens Android's installer. Allow installs from MCU Flasher the first time, then tap **Open** after the install to restart on the new version. Builds run from Android Studio never update themselves.

## Compile and upload

1. Open a sketch and choose the board above the editor.
2. For third-party Arduino libraries, choose **Sketch actions → Add library**, with or without a board chosen. Search the Arduino Library Manager index and install a library. Installation includes its required dependencies. Installed libraries serve every sketch and board (those written for the board's architecture first) and work offline. Add the library's `#include` to your sketch and compile.
3. Tap **Compile**. Builds work offline once Bootstrap has prepared the board packages. The Build Console shows compiler diagnostics, selected libraries, flash usage, and elapsed time. Each sketch keeps its firmware for each board in `.build/`, so Compile and Upload reuse it, across restarts, until the sketch, the board or the installed libraries change. **Sketch actions → Clean** deletes it.
4. Connect the board through an OTG adapter or a USB data cable and tap **Upload**. The app lists CP210x, CH34x, CH343/CH9102, FTDI, PL2303 and native USB serial ports and selects a lone device for you. Grant USB access and allow upload notifications the first time. Upload compiles first when no saved build matches, closes the serial monitor for the write, and opens it again afterwards.
   - **ESP32** and **ESP8266** boards reset into the bootloader through DTR/RTS, as esptool does, and restart after the verified write. A board without that auto-reset circuit needs **BOOT** held while **EN** is pressed. ESP32 boards upload at 460800 baud (native USB at 115200), ESP8266 at 115200.
   - **Arduino Uno**, **UNO Mini**, and **Nano with the new bootloader** use 115200 baud with the Arduino bootloader.
   - **Nano with the old bootloader**, **Duemilanove (ATmega328P)**, and **Pro / Pro Mini (ATmega328P, 5 V at 16 MHz or 3.3 V at 8 MHz)** use 57600 baud. For Pro / Pro Mini, use a USB-serial adapter matching the board's voltage with DTR connected for reset.
   - **Wi-Fi (OTA):** ESP32 and ESP8266 boards running ArduinoOTA on the phone's Wi-Fi network appear under **Wi-Fi (OTA)**; **Search** asks again, and an IP address can be typed in when the network hides them. Upload sends the application with the sketch's OTA password, or asks for it, and warns first when the sketch does not start ArduinoOTA. Android 17 and later ask once for local network access.
5. The Upload panel shows the compile and upload log and how the board restarts. Its **Serial monitor** button, or **Sketch actions → Serial monitor**, opens the monitor once a board is attached by USB or found on Wi-Fi. Match the monitor baud to the sketch's `Serial.begin()`. **Send** writes a line with the chosen ending (CRLF by default), also in the monitor that opens by itself after an upload. Over Wi-Fi the monitor reads the sketch's command server on TCP port 5000. The monitor shows ANSI colors and tints log levels as the desktop does, and web addresses, IP addresses and `.local` names open in the default browser. **Sketch actions → Secret Keys** sits beside Serial monitor.

### MicroPython

**Compile** checks the syntax of every `.py` file; nothing is built. **Upload** goes over USB:

1. A board that does not run MicroPython gets MicroPython 1.29.0 first, which replaces the Arduino sketch on it. An ESP32-S3 with octal PSRAM gets the build for that PSRAM. The ESP32-P4 firmware is for silicon up to v1.99.
2. The app stops the running program, copies `data/`, the modules, `boot.py` and `main.py`, and checks each file on the board. If the upload stops halfway, the old files stay. Files that are no longer in the sketch stay on the board.
3. The board restarts into `main.py`, and the Serial monitor opens at 115200 baud. **Send** types a line into the running program, and **Ctrl+C** stops it at the `>>>` prompt, where **Send** runs Python.

`from secret_keys import WIFI_PASSWORD` reads a key from **Secret Keys**; Upload sends only the keys the sketch names.

On an ESP32-S2, S3 or P4 connected through its own USB port, the board comes back as a new USB device after its first MicroPython firmware: grant access again, then upload again. To write other firmware over that port later, hold **BOOT**, press and release **EN**, release **BOOT**, and upload.

WebREPL uploads over Wi-Fi, custom firmware builds and erasing a board stay on the desktop.

The screen stays on while the app prepares boards, compiles, uploads or changes libraries. When you switch to another app, compiles, library installs, Wi-Fi uploads and AI replies keep running, and a notification says when each one finishes or fails. In the editor, the AI icon pulses while the assistant works with its panel closed.

In the AI assistant you can scroll up and read while a reply or its thinking streams in; the chat follows the newest line again once you scroll back to the end. A reply that reaches the model's output limit continues by itself, and the conversation is summarised once it reaches 400k tokens. Ask the assistant to install or download a library and it installs it, with its dependencies, from the Arduino Library Manager. Name it as the Library Manager does, with an optional `@version`, or by one of its headers; a name that isn't exact gets close suggestions. Ask it to change a board option, such as the CPU frequency, partition scheme or PSRAM, or to put the options back to default, and it changes the sketch's **Flavour** and says what changed. An AI edit's preview marks removed lines red, changed lines blue and added lines green.

Every AI conversation has its own ID, such as `mc-flshr-AI-7K2QX9B4M1ZT8WRA`, shown under the chat and in the list behind the clock, each with a copy button. Conversations from before have one too. Write an ID in a message of another conversation, in the same sketch or another one, and the assistant goes on from that conversation: it gets its summary, its newest messages and the text of its files. The first conversation stays as it is. Conversations are kept on the phone, so an ID works on that phone with the same account.

The paper clip in the message box attaches files: up to 10 in one message, together under 50 MB. Choose **Files**, **Photos** or **Paste image**, or paste an image straight into the message box. The assistant reads text files of any kind (code, logs, CSV, JSON), PDFs that hold text, and pictures; a file of another kind is refused with the reason. Of a long text it gets the start and the end, and of a long PDF the first pages, which the file's label says. Not every model reads pictures: the model list marks those that do, and a notice appears when the chosen one is not known to. A model that refuses a picture answers without it and the reply says so. The values of your **Secret Keys** are replaced by their names in an attached text file. A picture is sent as it is, only smaller and without its location, so cover a password in it first.

The APK declares USB host support as required. Android also checks for that feature at runtime, and the app lists a board only when the phone enumerates it in host mode. A cable that only charges the device cannot carry this session.

If the ESP32 log shows download mode, release BOOT before pressing EN again. If the sketch crashes or the board keeps restarting, the app names what the log shows: a brownout (power the board from a powered hub or its own supply), a crashing sketch, or no valid firmware. If you see no output, check the monitor baud and reset the board. After an interrupted upload, reconnect the board, grant USB access again, and upload again.

## Build and maintain

Use JDK 25 for the Gradle daemon and install Android SDK platforms `android-37.2`, Build Tools `37.0.0`, NDK `30.0.16248370`, and SDK CMake `4.1.2`. Current versions live in the wrapper, Gradle version catalog, `app/build.gradle.kts`, and `app/src/main/cpp/CMakeLists.txt`. The first native build fetches and verifies Espressif's pinned source archive, and `tools/prepare_mpy_cross.py` builds MicroPython's syntax checker from `installers/micropython-1.29.0.tar.xz` with the NDK. Licenses for MCU Flasher, Sora Editor, USB Serial for Android, ESP Serial Flasher, MicroPython, and the bundled stub are included in the APK.

From this directory, run

```sh
./gradlew :app:testDebugUnitTest :app:lintDebug :app:assembleDebug :app:assembleRelease :app:bundleRelease --warning-mode=all
```

Before cutting a release, check the latest compatible **stable** versions of Gradle, AGP, Kotlin, AndroidX, Android SDK tools, Sora Editor, USB Serial for Android, and ESP Serial Flasher. Update the pins together, retain the wrapper and native download checksums, and rerun the host and device checks. The CMake patch records the successfully detected v2.1.0 flash capacity in the loader context so later writes use that result. Review whether the patch is still needed when updating Espressif's source.

Builds currently package `arm64-v8a` and set minSdk 24. `:app:assembleRelease` signs the minified APK with this machine's debug key (`signingConfigs.debug`); the GitHub release ships it as `MCU_Flasher.apk`. An update installs over an earlier APK only when both carry the same signing key. Keep signing keys, passwords, APKs, bundles, SDK paths, and build outputs outside Git. For Play, upload a signed Android App Bundle through Play App Signing.

```sh
zipalign -c -P 16 -v 4 app-release.apk
apksigner verify --print-certs app-release.apk
apkanalyzer manifest min-sdk app-release.apk
```

Confirm each native ELF LOAD segment is at least 16 KiB aligned with the NDK's `llvm-readelf -lW`. Install and repeat the physical acceptance flow with the signed release artifact. Desktop Bootstrap and the public desktop ZIP omit this Android project.

## Qualification

Run the physical flow on the exact board, bridge, and USB-host phone before advertising any compatibility. Include Android API 24 and a 16 KiB page-size arm64 device in the corresponding qualification. Wireless ADB leaves the phone's USB port available to the board. Verify denial, wrong chip or flash size, detach before and during writes, activity recreation, force-stop, fresh permission and explicit retry.

Record the APK SHA-256 and signing certificate, source revision and tool versions, Android version and ABI, phone model, USB host result, board revision and chip, bridge VID/PID, cable and power setup, sketch and board, per-image verification, boot output, and interrupted-upload recovery result. The host checks cover the build, unit tests and lint.
