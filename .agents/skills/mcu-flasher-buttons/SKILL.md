---
name: mcu-flasher-buttons
description: "Press MCU Flasher's Clean, Compile and Upload buttons with the mcu-flasher command, so the user watches the build or upload in the Build Console, add the sketch's Web Bundle (data/ web page files) and install an Arduino library the user asks for; use it whenever the sketch needs a compile, an upload, a clean, a new web page or a library, instead of running PlatformIO, arduino-cli, esptool, mpy-cross or mpremote yourself."
---

# MCU Flasher's buttons: Clean, Compile, Upload, Web Bundle and libraries

Press MCU Flasher's **Clean**, **Compile** and **Upload** buttons with the `mcu-flasher` command
(`mcu-flasher-buttons`): the user watches the action in **Build Console** while it runs, and the command prints
its outcome for you. Never build, upload or clean the sketch yourself with PlatformIO, arduino-cli, esptool,
mpy-cross or mpremote: MCU Flasher owns those tools, the selected board and port, and the serial connection.
**Reset** and the MicroPython firmware actions stay with the user.

Run the command in the sketch folder (or below it). It presses the button for the sketch MCU Flasher has open,
exactly as a click would, waits until the action ends, then prints the **Build Console**'s last lines and the
outcome:

- `mcu-flasher compile` saves the editor's files and compiles for the board selected in **Controls**.
- `mcu-flasher upload` saves, compiles when the source changed, and uploads through the selected port: USB, or a
  board's Wi-Fi (OTA) port (`wifi-ota`). Upload writes a real board, so press it only when the user asked for
  an upload or agreed to one.
- `mcu-flasher clean` clears this sketch's build caches (a MicroPython sketch rebuilds its `.venv`, which needs
  internet), without the question the button asks. Use it for a stale or broken build, or when the user asks.
- `mcu-flasher web-bundle` adds the sketch's **Web Bundle** as the tab bar's **+** chip does: `data/index.html`,
  `data/style.css` and `data/app.js` from MCU Flasher's template, opened in the editor, while files that already
  exist stay as they are. Run it before writing a web page the board serves (`html-preview`); it needs no board.
- `mcu-flasher library "NAME"` installs an Arduino library from the Arduino library index, as the Library
  Manager's **Download** does, into MCU Flasher's libraries, where every Compile finds it. NAME is the library's
  name (`mcu-flasher library "Adafruit NeoPixel"`) or one of its headers (`Adafruit_NeoPixel.h`); add `@VERSION`
  for a release other than the latest (`mcu-flasher library "Servo@1.2.1"`). Run it only when the user asks for a
  library or agrees to one: name the library and ask first. When the name fits several libraries, it prints the
  close names: ask the user which one. Never install a library with arduino-cli or PlatformIO, or download one
  into the sketch yourself. MicroPython sketches have no Arduino libraries.
- `mcu-flasher wait` waits for the press that is still running and prints its outcome.

Exit status: 0 succeeded; 1 failed or the user stopped it; 2 MCU Flasher did not press the button and the
command printed why (no board or port selected, another action or a Resources download running, or AI edits
the user has not reviewed yet); 3 MCU Flasher did not answer (closed, or another sketch is open).

- A board's first build can take several minutes. Give the command up to 10 minutes. If your tool stops it
  sooner, the action goes on in MCU Flasher: run `mcu-flasher wait` for its outcome.
- One action runs at a time. Never press again while one runs; wait for it instead.
- When AI edits wait for the user's review, Compile and Upload wait too. Ask the user to accept or decline them
  in the editor, or to turn on Settings > AI Assistant > Auto Mode, then press again.
- After a failed Compile or Upload, fix the source from the printed diagnostics or `.mcu_flasher_build_cache/build_console.log`, then press
  again. After an Upload, read what the board prints in `.mcu_flasher_build_cache/serial_monitor.log` (`serial-monitor-output`).

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
