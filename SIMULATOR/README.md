# MCU Simulator

Draw a circuit, write the sketch for each board in it, and press **Play**. The simulator runs it on an emulated **Arduino Uno**, **ESP32 DevKit V1**, **ESP32 DevKitC V4**, **ESP32-S3**, **ESP32-C3**, **ESP32-CAM**, **XIAO ESP32-S3 Sense** or **micro:bit**, or on a bare **ATtiny85**, **ATtiny45** or **ATtiny25**, and the parts behave as they would on a bench: they dim, stall or burn out when they are wired or powered wrongly.

Each board takes the languages that it takes on a real bench: Arduino C++ everywhere, **MicroPython** on the ESP32 boards and the micro:bit, plain **C** on the Uno and the ATtiny, and the **micro:bit's own C++**.

It needs no board either: a circuit of batteries, supplies, transistors, chips and instruments [runs by itself](#electronics-without-a-board).

It comes with MCU Flasher and runs the same sketches.

![MCU Simulator](mcu_simulator/selftest/window_light.png)

## What it needs

- A 64-bit AMD or Intel computer (AMD64). ARM is not supported.
- Windows 10 or 11, Ubuntu 24.04 LTS or newer, Linux Mint 22 or newer, or Fedora 44 or newer.
- About 1 GB of free disk space, and about 5 GB more while the optional ESP32 compiler installs.
- The complete MCU Flasher folder around this one. Get it as described in the [main README](../README.md).

## Start

| System | Open this file in `SIMULATOR` |
| --- | --- |
| Windows | `WINDOWS.exe` |
| Ubuntu | `UBUNTU` |
| Linux Mint | `LINUX_MINT` |
| Fedora | `FEDORA` |

Every start installs updates by itself, then checks what the simulator needs and installs what is missing: Qt, the processors of the Uno and the micro:bit, the ESP32 emulators, Arduino CLI and the compilers for the Uno, the ATtiny and the micro:bit. It uses the Python, Qt and Arduino CLI of MCU Flasher when they are there. When MCU Flasher or MCU Lite is missing from the folder, it downloads that again. The first start needs the internet and takes a few minutes. On Linux it may ask for your password to install system libraries. Setup also adds MCU Simulator, MCU Flasher and MCU Lite to the Start menu or applications menu. Another Python on the computer is never used.

The **ESP32 compiler** is for Arduino C++ on the ESP32 boards. MicroPython does not need it. It is optional, because it is about 1 GB to download and uses about 3.3 GB. Setup offers it until it is installed, except when it opens a circuit without an ESP32 board.

From a terminal on Linux:

```bash
SIMULATOR/run.sh                                        # set up what is missing, then open the simulator
SIMULATOR/run.sh path/to/firmware.hex                   # run a finished Uno build (.hex, .elf or .bin)
SIMULATOR/run.sh --board esp32-devkit-v1 path/to/flash.bin
SIMULATOR/run.sh --setup esp32                          # only set up, with the ESP32 compiler
```

`WINDOWS.exe` takes the same firmware and `--board` options.

## Projects

A project is a folder with the circuit and one sketch project for each board:

```text
Two Boards/
  Two Boards.mcusim
  sketches/
    Sender/Sender.ino
    Receiver/main.py
```

- **New** creates a project with an empty circuit. **Ghost Sketch** is a temporary one, and saving it asks for a folder.
- **Existing** opens a project, or a sketch in any of the languages below, which is copied into a new project. **Recent** and **Open windows** go back to a project. **Cloud** has two sections: your simulator projects, with every board's sketch, and the sketches of your MCU Flasher account.
- **Cloud** in the top bar is about the open project. Its cloud has a check mark when the project is linked to a copy there, and an arrow when it is only on this computer: upload it once, then push your changes, pull newer ones or go back to an older version. Downloaded projects are in `Cloud/SIMULATOR`, and MCU Flasher's sketches in `Cloud/MCU`.
- **Share project** in Cloud's Actions makes an ID for a project, and **Shared Sketch**, beside **Ghost Sketch**, opens one that you got. IDs of projects begin with `mc-flshr-simul-`, and your copy is saved in the `SHARED` folder. The ID of a sketch, `mc-flshr-sktch-`, opens here too, for a board or as a new project.
- Saving a new project starts in your Documents folder. From then on the project saves itself every ten seconds, with the code of every board, also while the AI works on it. Point at **Project** to see when that last happened. If the title says **(not saved)**, the same place tells you why.
- A project that you never saved has no folder yet, so closing it still asks. Should the Simulator or the computer stop before that, the next start offers the project again.
- When you delete a board, the Simulator asks whether to keep its sketch. A kept one stays in the menu above the code, for another board.
- The menu above the code chooses the sketch of the board: one from this project, a new one, or **Add a sketch project…** for a copy of any other sketch. The original stays as it is.
- Projects from before still open. Saving one puts its sketches into folders.

A sketch of MCU Flasher opens here as a copy, and the copy follows when you save newer code there. For a real board, open the board's folder under `sketches` in MCU Flasher.

## Languages

The **Sketch** page of a new board first asks for the language, and starts an empty sketch in it. If you press Play or start an assistant without choosing, it is Arduino C++. After that the sketch's files say what it is written in, and its name stands beside the sketch's. For another language, open the list above the code and choose **New sketch…**. The sketch before it stays in the project.

| Language | Boards | Main file |
| --- | --- | --- |
| **Arduino C++** | All | `Name.ino` with `setup()` and `loop()` |
| **Arduino C**, which is plain C | Arduino Uno, ATtiny85, 45 and 25 | `Name.c` with `main()` and `avr/io.h`, as avr-gcc builds it |
| **MicroPython** | ESP32 boards, micro:bit | `main.py` |
| **micro:bit C++** | micro:bit | `Name.ino` that includes `MicroBit.h` and has a `main()` |

**MicroPython** needs no compiler, so Play starts at once. The ESP32 boards run MicroPython 1.29 and the micro:bit the maker's own 1.1.1. Other `.py` files beside `main.py` can be imported, and an ESP32 also gets the files of the `data` folder, in `/data`. Errors show in **Serial**, with their line. There **Stop** interrupts the program and gives the `>>>` prompt, where you can type Python, and **Restart** starts `main.py` again. WiFi, web servers, Bluetooth Low Energy, I²C, SPI, PWM, NeoPixels and the ADC work as they do in Arduino C++.

**micro:bit C++** uses the board's own runtime, Lancaster University's DAL: `MicroBit uBit;`, `uBit.init()`, then `uBit.display`, `uBit.io`, `uBit.radio` and the rest. CODAL is the runtime of version 2 of the board, which the simulator does not have.

## Build a circuit

1. Choose a board or part in **Components** and click the map to place it. A circuit can hold up to eight boards, also several of the same kind.
2. Click a pin and then another pin to wire them. Click the map in between to place bends.
3. Write the sketch in **MCU → Sketch**, and press **Play**. An ATtiny gets its sketch [through an Uno](#esp32-and-attiny).

Parts, ESP32 boards, the ATtiny and the micro:bit's breakout also stand in a breadboard: drop one on the holes and its pins are connected. Two parts whose pins touch are connected too, without a wire.

| To do this | Use |
| --- | --- |
| Move around the map | Hold the middle mouse button, or the right button on an empty spot, and drag |
| See the whole circuit, or copy a picture of it for an AI | **Fit** and **Capture** in the corner of the map |
| Select several things | Drag with the left button on an empty spot, or `Ctrl`+click |
| Zoom | Scroll, or `+`, `-` and `0` |
| Rotate a part by 45°, or mirror it | `R`, `Shift+R`, `M` |
| Change a part's settings | Double-click it |
| Set a sensor's light, distance, motion, bend, force or gas | Choose the sensor, then drag the control beside it. **Show control** on its card keeps that on the map |
| Turn a knob | Drag it, or scroll for one small step |
| Keep a pushbutton or a key of a keypad down while it runs | Right-click it. Right-click again to let it go |
| Press a button or flip a switch with your keyboard | Click the part and choose its **Trigger key**. See [below](#trigger-keys) |
| Plug USB in or out | Click the board's USB plug |
| Restart one board | Press its `RESET`, `RST` or `EN` button |
| Branch a wire | Double-click the wire, then click where the new one goes |
| Give a wire one more turn | Right-click the wire, choose **Add joint**, then click where the turn goes |
| Move a joint | Drag it along its wire |
| Undo, redo, copy, paste, delete | `Ctrl+Z`, `Ctrl+Y`, `Ctrl+C`, `Ctrl+V`, `Delete` |
| Choose a wire's color | Right-click the wire. **Edit colors…** changes the list |
| Hide the panel on the right | Click the slim handle beside it |
| Switch between light and dark | Click the sun or the moon at the upper right |
| See whether the graphics card draws the map | Click the icon at the upper left. It draws by itself wherever there is a real one, and the processor does where there is none |
| Print | `Ctrl+P` |
| Put a picture on the map | Copy it anywhere, then press `Ctrl+V` on the map. Drag its corner to resize it |
| Draw on the map | **Components → Label → Drawing**: pen, pencil, marker, eraser, sizes and colors. `Esc` ends it |
| Play or pause, pause, stop, reset | `F5`, `F6`, `F7`, `F8` |
| Show or hide the charge flow | `F9` |
| Save, open | `Ctrl+S`, `Ctrl+O` |

- **Play** first compiles only the sketches that changed. **Compile & Upload** loads one board and leaves the others running.
- **Pause** stops the time and leaves everything as it is. You can add, change, rewire or remove parts then, and **Play** goes on from there.
- **Stop** ends the simulation. **Reset** repairs broken parts and boards, restarts them with the code they have, and clears the Build Console and Serial Monitor of every board.
- **Sketch** opens every file of the project: `.ino`, `.c`, `.cpp`, `.h`, `.hpp`, or `.py` for MicroPython, then `.md` with a preview, `.txt`, `.html`, `.css` and `.js`. The web files come after a divider.
- The small red key beside those tabs opens MCU Flasher's Secret Keys. A sketch uses a key by its name, as it does there.
- **Build** has the board's Build Console. The card at the lower left of the map lists how the build of every board went.
- Click a part to see its card at the top right of the map: what it does now, its controls and its settings.
- **Inspector** shows the chosen board and every part wired to it, with the volts, amperes and watts that each one receives or delivers. A battery also shows how much charge it has left.
- **Serial** shows and sends text at the baud rate you choose. It follows `Serial.begin()` until then. At another rate the text is unreadable, as on a real board.
- **Diagnostics** says before Play what will not run and what would burn or short, with a fix for each problem. **Wire it** and the **Delete** buttons do the fix.
- **Schematic** draws the same circuit as a diagram, which you can rearrange and rewire. It runs from left to right: supplies, boards, then what they drive. **Components** beside it lists what the circuit is made of.
- **Print** saves the circuit, the schematic and the table as one PDF. Each time you choose the default folder, `Exports` beside your Arduino libraries (`_MCUFlasherByNaph_src`), or another one.
- **Resources** shows the installed Arduino libraries and the library index, and installs more.

## Trigger keys

Give a button or a switch a key of your keyboard, and press that instead of clicking. With `Q`, `W`, `E` and `R` on four pushbuttons you can play them all at once.

1. Click the part on the map. Its card has the field **Trigger key**.
2. Click the field and press a key: a letter, a digit, a sign, `Space`, `Enter`, an arrow, `Insert`, `Home`, `End`, `PgUp`, `PgDn`, or `F1` to `F4` and `F10` to `F12`. `Backspace` takes the key away again.
3. Press **Play** and use it.

- A pushbutton, a key of a keypad or of the IR remote and a board's button stay down as long as you hold the key. A slide switch, a DIP switch and the output switch of a supply or the function generator flip with each press.
- A part with many keys has them behind **Trigger keys…** on its card. The ones for a board's `RESET`, and for A and B of a micro:bit, are in **Inspector**.
- A key works one button. If you choose one that is in use, the simulator names its button and asks before it moves the key.
- The keys rest while the simulation is stopped, and while you type in a sketch, the Serial Monitor, another field, the AI tab or a web page. Click the map to use them again. They rest on the Schematic tab too, because `R` and `M` turn symbols there.
- The keys are saved with the project. A copy of a part has no key. Point at a button on the map to see its key.

## Electronics without a board

Leave the board out, place a battery, a **DC supply**, an **AC supply** or the **Function generator**, and press **Play**. The multimeter, the oscilloscope, Inspector, **Diagnostics** and saving work as they do with one.

- Every part follows the typical curve of its datasheet: diodes and LEDs with their exponential curve, transistors with a gain that falls at high current, op-amps with their speed and their limits, coils and motors with the voltage that they give back.
- A test measures every kind of part and every board against the numbers of its datasheet.
- We compare 81 circuits with SPICE, the program that engineers use for this. Steady voltages agree within a few thousandths of a volt, and waves, ripple and spikes within 1.2 %. A few differ on purpose, where SPICE's part is ideal and ours has the limits of the real one: without a diode, a coil's spike ends where the transistor breaks down.
- For plus and minus around a middle, as an op-amp likes it, put two supplies or batteries in a row and wire the middle to the GND of a **Function generator** or a board. Without either, the lowest minus is the ground.
- Simplified: a stepper's coils are resistances, a regulator lets no ripple through, the outputs of logic chips and boards hold their voltage and only warn when they give too much, only a lamp's filament changes with its heat, and two equal parts are exactly equal.
- A running circuit has a processor core of its own, so moving the map does not slow it down. A circuit that is too much for that core runs slower than real time, and its values stay right.

## AI

The **AI** tab has the assistants of MCU Flasher: Antigravity, Codex, Claude, Hermes and OpenCode. They use your own account with their makers. An assistant works in the open project, also in a Ghost Sketch that is not saved yet. It can:

- place, move, align and wire parts, and change their settings
- read the schematic and arrange it: its symbols, its wires, and which pin a wire goes to
- edit the sketches, compile and upload them, and run the circuit
- press buttons, use the Bluetooth phone, read the Inspector, the pins and the Serial Monitor, and take pictures of the circuit and the schematic

You see each step on the circuit, and **Undo** takes back what it changed there. Codex runs with `--yolo`: it acts without asking you first. On Windows, open MCU Flasher once first, because the assistants come with it.

## Parts

| Component | Pads | Typical wiring | Interaction |
| --- | --- | --- | --- |
| **LED** | `A` (anode, the longer leg), `K` (cathode) | Digital or PWM output → series resistor → `A`. Connect `K` to `GND`. | Brightness follows the current: the resistor, the PWM duty and the voltage of an overloaded board. Sustained overcurrent or excessive reverse voltage can burn it out. Choose its color, 3 or 5 mm, forward voltage, wavelength and highest current in **Properties**; a color brings its usual data along. |
| **RGB LED** | `R`, `G`, `B`, `COM` | `R`/`G`/`B` → a resistor each → three PWM pins (e.g. D9/D10/D11). `COM` → `GND`, or 5 V for common anode. | `analogWrite` mixes any color, and Inspector shows the mix as three numbers from 0 to 255. With one resistor for all three only red lights, because red needs the least voltage. Choose common cathode or anode in **Properties**. |
| **Pushbutton** | `1.l`, `1.r`, `2.l`, `2.r`. Both legs of a side always connect. | One side → D2, the other → `GND` with `INPUT_PULLUP`, or → 5 V with a pull-down resistor from D2 to `GND` | Hold the body on the canvas or the **Hold to press** button in Inspector. A right click keeps it down. |
| **Membrane keypad** 4x3 and 4x4, **Button matrix** 4x4 | `R1` to `R4` and `C1` to `C3` or `C4` | Rows and columns → eight pins, or seven for the 4x3. The library **Keypad** comes with the simulator and needs no resistors. | Press a key while the circuit runs. A right click keeps it down, so you can hold several. Three keys at the corners of a rectangle also press the fourth, as on a real one. |
| **Diodes**: 1N4007, 1N4148, 1N5819 Schottky, Zener, TVS | `A` (anode), `K` (cathode, the end with the band) | In series, `A` toward the plus side. A Zener or TVS diode goes backward across the voltage it limits, behind a resistor. | Inspector shows the current. They lose less voltage at a small current, and a Zener holds its voltage best at 5 mA or more. Set the voltage of a Zener or TVS diode in **Properties**. Too much current or reverse voltage burns it out. |
| **Potentiometer** | `W`, `VCC`, `GND` | `W` → A0–A5, `VCC` → 3.3 V or 5 V, `GND` → GND | Turn its knob on the map, or use the slider in Inspector. |
| **Photoresistor module** | `S`, `VCC`, `GND` | `S` → an analog pin, `VCC` → 3.3 V or 5 V, `GND` → GND | The light slider changes the analog output within the selected supply. |
| **Resistor** | `1`, `2` | Any net. Works as a series, pull-up, pull-down or divider resistor. | Set resistance and power rating (0.125 to 50 W) in **Properties**. The resistor opens if it has to turn more watts into heat than its rating. |
| **Breadboards** | Rows `A`–`J` with 17, 30, or 63 columns. Small and full-size boards include `T+`, `T-`, `B+`, and `B-` rails. | Feed each rail with the required supply or ground. Attach signal and component leads to the strip holes. | Groups `A`–`E` and `F`–`J` each connect five holes per column. The full-size split model disconnects rail holes 25 and 26. |
| **Passive buzzer** | `S`, `GND` | `S` → a digital/PWM pin, `GND` → GND | Sounds only on a changing signal, such as from `tone()`. It trembles and sends out waves while it sounds, without a sound here, and Inspector shows its frequency. |
| **Active buzzer** | `S`, `GND` | `S` → a digital pin, `GND` → GND | Has its own tone of 2300 Hz, so HIGH is enough. More than 8 V destroys it. |
| **Text** | None | Anywhere on the map | A note or a label. Click it on the map, type in its card, and choose size, color and a paper behind it. It is saved and printed with the circuit. |
| **Image**, **Drawing** | None | Anywhere on the map | A picture that you copied, and what you draw yourself. Double-click a drawing to go on with it. |
| **Servo motor** | `SIG`, `VCC`, `GND` | `SIG` → D9 (or another GPIO), `VCC` → 5V, `GND` → GND | Measures the command pulse (544–2400 µs) and turns the horn toward the resulting angle at up to 360°/s. Slows down below 5 V and shows **no power** below 3.5 V, or when `VCC` or `GND` is missing. |
| **Servo 360°** | `SIG`, `VCC`, `GND` | `SIG` → D9 (or another GPIO), `VCC` → 5V, `GND` → GND | Uses pulse width to set continuous speed and direction. Slows down below 5 V. Stops near 1,500 µs or when the signal or power drops. |
| **DHT11**, **DHT22** | `DATA`, `VCC`, `GND` | `DATA` → a digital pin with pull-up, `VCC` → 3.3 V or 5 V, `GND` → GND | Set the temperature and the humidity. The DHT22 measures −40 to 80 °C and 0 to 100 % in steps of 0.1, every 2 seconds. The DHT11 measures 0 to 50 °C and 20 to 90 % in whole numbers, every second. |
| **HC-SR04** | `TRIG`, `ECHO`, `VCC`, `GND` | `TRIG` and `ECHO` → two digital pins, `VCC` → 5 V, `GND` → GND | Drag the target in the field in front of it. It sees 2 to 400 cm, and the ECHO pulse follows the distance. |
| **Tilt**, **temperature** (TMP36) and **soil moisture sensor**, **phototransistor**, **photodiode** | Two legs, or `VCC`, `GND` and an output | The output → an analog pin. The two-legged ones need a resistor. | A slider above the part sets what it measures. |
| **Gas sensors** MQ-2 to MQ-9, 131, 135 to 138, 214 | `VCC`, `GND`, `DO`, `AO`. The bare MQ-214: `H1`, `A`, `B`, `H2` | `VCC` → 5 V, `AO` → an analog pin | A slider sets how much of its gas is in the air. Each has the curve of its data sheet. |
| **IR distance sensor** GP2Y0A21 | `VO`, `GND`, `VCC` | `VO` → an analog pin, `VCC` → 5 V | Drag its target. It sees 10 to 80 cm. |
| **ToF distance sensor** VL53L1X | `VCC`, `GND`, `SDA`, `SCL`, `XSHUT`, `GPIO1` | I²C, address `0x29` | Drag its target. It sees 4 to 400 cm to the millimetre. Works with the libraries of Pololu and SparkFun. |
| **Capacitors**: ceramic, film, electrolytic, tantalum, super | `1`, `2`, or `+`, `-` where the polarity matters | Across a supply to smooth it, in series to couple, or with diodes to step a voltage up. | They charge and discharge through time. Set the capacitance and the voltage rating in **Properties**. Too much voltage or the wrong polarity breaks one. |
| **OLED SSD1306** | `SDA`, `SCL`, `VCC`, `GND` | `SDA` → A4, `SCL` → A5, `VCC` → 3.3 V or 5 V, `GND` → GND | I²C breakout with default address `0x3C` and optional `0x3D`. The canvas shows its framebuffer. |
| **LCD** 16×2 to 20×4 | `GND`, `VCC`, `VO`, `RS`, `RW`, `E`, `D0`–`D7`, `A`, `K` | `VCC` → 5 V, `GND` and `RW` → GND. `VO` is the contrast, `A` and `K` the backlight. In 4-bit mode use `RS`, `E` and `D4`–`D7`. | Works with the LiquidCrystal library. Set the rows and columns in **Properties**. |
| **LCD with I²C** | `GND`, `VCC`, `SDA`, `SCL` | `VCC` → 5 V, `SDA` → A4, `SCL` → A5 | Works with LiquidCrystal I2C. Address `0x27`, or another one in **Properties**. Turn its blue trimmer for the contrast. |
| **SD card module** | `GND`, `VCC`, `MISO`, `MOSI`, `SCK`, `CS` | On an Uno `VCC` → 5 V, `MISO` → D12, `MOSI` → D11, `SCK` → D13, `CS` → a digital pin. On an ESP32 its SPI pins | Choose 4 to 128 GB and the drive or folder in Properties. The card is one FAT32 file that grows as the sketch fills it, and stays after Stop. It is kept in the project, in `.components/sd_card`, until you choose another folder. The Cloud does not take it along. Works with the SD library, from **Resources** on an Uno. |
| **Touch TFT 2.8"** (ILI9341 240×320, XPT2046, SD slot) | `VCC`, `GND`, `CS`, `RESET`, `DC`, `MOSI`, `SCK`, `LED`, `MISO`, `T_CLK`, `T_CS`, `T_DIN`, `T_DO`, `T_IRQ`, `SD_CS`, `SD_MOSI`, `SD_MISO`, `SD_SCK` | Screen, touch and card share the board's SPI pins, each with a CS pin of its own. `LED` → 3.3 V | Press the glass while the circuit runs to touch it. Its card works like the SD card module's. Works with Adafruit ILI9341, XPT2046_Touchscreen and SD. TFT_eSPI cannot reach it in the Simulator. |
| **TFT GMT130-V1.0** (ST7789, 240×240) | `GND`, `VCC`, `SCK`, `SDA`, `RES`, `DC`, `BLK` | `VCC` → 3.3 V, `SCK` → D13, `SDA` → D11, `RES` and `DC` → two digital pins | Works with ST7789 AVR and Adafruit's ST7789 library, which setup installs. The display has no CS pin, so use SPI mode 3. Its card shows the refresh rate and the FPS. |
| **Multimeter** | `V`, `COM`, `10A` | V: `V` and `COM` across a part. A: `10A` and `COM` in line with it. W: `10A` and `COM` in line, and `V` on the other side of the load. | Turn the rotary switch with a click or a scroll, also while the circuit runs. |
| **USB cable with bare wires** | `V+`, `D-`, `D+`, `GND` | `V+` and `GND` feed a circuit | 5 V and 0.5 A, with its own symbol in the schematic. |
| **WiFi router** | None | ESP32 boards join it by its name and password | Set name, password, channel, signal and internet under **Network settings…** in Inspector. |
| **Bluetooth phone** | None | Lists every ESP32 board, by name and signal, and which board it is connected to | Works like a scanner app. Choose a device on its card, connect, then read, write and listen to its values. |
| **Voltage regulators** L7805 (5 V), L7806 (6 V), L7809 (9 V), L7812 (12 V), L7815 (15 V), L7824 (24 V), LD1117V33 (3.3 V) | `VCC` (IN), `GND`, `V+` (OUT) | A supply at least 2 V higher → `VCC`, up to 35 V, or 40 V for the L7824. `V+` → what needs the steady voltage, up to 1.5 A | Inspector shows the output and how warm the regulator is. Above 150 °C it rests until it has cooled down. |
| **Adjustable regulator** LM317 | `ADJ`, `OUT`, `IN` | 240 Ω from `OUT` to `ADJ` and a resistor R from `ADJ` to GND give 1.25 V × (1 + R / 240 Ω) | With a potentiometer as R you turn the voltage. |
| **Transistors** 2N2222 (NPN), 2N2907 (PNP), TIP120 (Darlington), 2N7000 and BS250 (small MOSFETs), IRLZ44N (N-channel MOSFET), IRF9540N (P-channel) | `E`, `B`, `C` or `G`, `D`, `S` | A pin → 1 kΩ → `B`, or straight to `G`, with the load at `C` or `D` | They open as far as their base current or gate voltage tells, and burn out from too much current, voltage or heat. |
| **DC motor**, **Hobby gearmotor** | `M+`, `M-` | Through a transistor or the L293D, from a supply of its own | They speed up and slow down with the voltage and PWM, and turn the other way with the wires swapped. Put a diode across one, or the voltage that it gives back heats the transistor. |
| **Vibration motor** | `M+`, `M-` | Like a DC motor, from 3 V | It shakes, the more the faster it turns. |
| **Stepper motor 28BYJ-48**, **ULN2003 driver**, or both as one | Motor: `BLUE`, `PINK`, `YELLOW`, `ORANGE`, `RED`. Driver: `IN1`–`IN4`, `GND`, `VCC`, `A`–`D`, `COM` | `IN1`–`IN4` → four pins, `VCC` → a 5 V supply. The motor's plug fits the driver's socket. | Works with the Stepper library. The axle turns step by step, and the driver's LEDs show its coils. |
| **Relay SPDT** and **DPDT** without a module | `COIL1`, `COIL2`, `COM`, `NC`, `NO`, twice for the DPDT | The coil needs a transistor and a diode. | The lever on its case shows which way the contact lies. |
| **Inductor** | `1`, `2` | In series to smooth a current | Set inductance, unit and current rating in **Properties**. It looks like what one buys for these values. Switched off without a diode, it makes a high voltage. |
| **Transformer** | `1`, `2` (primary), `3`, `CT`, `4` (secondary) | An **AC supply** → `1` and `2`, the load, or a rectifier, at `3` and `4` | Choose the type (step-down, step-up, isolation, center tap, autotransformer), the core and both voltages in **Properties**. It passes only what changes: a battery heats it until it burns. |
| **1.5 V AA battery**, **1.5 V AAA battery** | `V+`, `GND` | Anywhere | A case with a switch. Right-click it for 1 to 4 batteries, in series for up to 6 V or in parallel for more current at 1.5 V. Its **Type** is zinc-carbon, alkaline, NiMH (1.2 V, rechargeable) or lithium. |
| **9 V battery** | `V+`, `GND` | Anywhere | Its **Type** is zinc-carbon, alkaline or lithium, or rechargeable: NiMH, NiCd (8.4 V), Li-ion (7.4 V) or LiFePO4 (9.6 V). |
| **Coin cell** | `V+`, `GND` | Anywhere | Its **Type** is CR2016, CR2025, CR2032 or CR2450 (3 V), LIR2032 (3.7 V, rechargeable), LR44 (1.5 V) or SR44 (1.55 V). The holder grows with the cell. |
| **Every battery** | | | It runs down by what it delivers, and warns from 20 %. **Runs down** makes that 60 or 3600 times as fast, so that you can watch it, or turns it off. **Charge** puts in a new one, also while the circuit runs. |
| **Light bulb** | `1`, `2` | Across a supply of its voltage | It glows as its filament gets hot, and burns out from too much voltage. |
| **NeoPixel**, rings of 12, 16 and 24, strips of 4 to 20 | `DIN`, `VCC`, `GND`, `DOUT` | A pin → 330 Ω → `DIN`, `VCC` → 5 V. `DOUT` → the `DIN` of the next one | Works with Adafruit NeoPixel and FastLED, on the Uno and every ESP32 board. |
| **DIP switches**: DPST, 4 × SPST, 6 × SPST | `A1`, `B1` and so on | `A` → GND, `B` → a pin with a pull-up | A click on a lever moves it, also while the circuit runs. |
| **Relay**, **Relay board** with 2 to 16 channels | `VCC`, `GND`, `IN`, `COM`, `NO`, `NC` | `IN` → a pin, `VCC` → 5 V, the load through `COM` and `NO` | Set the number of channels, and whether HIGH or LOW switches them on, in **Properties**. The red light shows the supply, and each green one a coil that is on. |
| **Slide switch** | `1`, `C`, `2` | `C` → a pin, `1` → GND, `2` → 5 V | Click it to move its slider. |
| **8-pin header** | `1`–`8` | In a breadboard, for wires | |
| **Photoresistor**, **Flex sensor**, **Force sensor** | `1`, `2` | With a resistor as a divider: 5 V → sensor → an analog pin → 10 kΩ → GND | Drag the slider that shows beside the chosen sensor. |
| **Ultrasonic 3-pin** | `SIG`, `VCC`, `GND` | `SIG` → a digital pin, `VCC` → 5 V | The ultrasonic sensor with one signal pin, as Parallax sells it under the name PING))). Drag its target, from 2 to 300 cm. |
| **PIR motion sensor** | `VCC`, `OUT`, `GND` | `OUT` → a digital pin, `VCC` → 5 V | Drag the person in its field, and `OUT` is HIGH for a few seconds. Turn its trimmers: **S** for how far it sees (3 to 7 m), **T** for how long `OUT` stays HIGH (0.5 to 300 s). |
| **Gas sensor MQ-2** | `AO`, `DO`, `VCC`, `GND` | `AO` → an analog pin, `VCC` → 5 V | Its slider sets the gas around it. `DO` goes LOW above the threshold, which its trimmer sets. |
| **IR receiver**, **IR remote** | `OUT`, `GND`, `VCC`. The remote has none | `OUT` → a digital pin | Hold a key of the remote on the map while the circuit runs. Works with the IRremote library. |
| **7-segment hex display** | `A`–`G`, `DP`, `COM` | Each segment → 220 Ω → a pin or a decoder. `COM` → GND, or 5 V for common anode | Choose its color, its data and common cathode or anode in **Properties**. |
| **7-segment clock display** | `SDA`, `SCL`, `VCC`, `GND` | `SDA` → A4, `SCL` → A5 | Four digits and a colon at `0x70`, for Adafruit's LED Backpack library. |
| **Batteries** 9 V, 1.5 V AA and AAA, coin cells | `V+`, `GND` | In a row, plus to minus, they add up | A load pulls their voltage down, and a short circuit damages them. |
| **Function generator** | `V~` (red), `GND` (black) | `V~` → what you test | 1 Hz to 1 MHz, 0 to 10 V, moved by −5 to +5 V, as a square, sine or triangle wave. It has 50 Ω inside, as real ones do. Turn its knobs, also while it runs. |
| **Oscilloscope** | `CH1`, `CH2`, `GND` | `GND` → the circuit's GND | Two channels with their own scale, from 1 µs to 500 ms for a square. It starts where channel 1 rises through the trigger level. |

The library also has these ICs, with the pins of their datasheets:

| Group | Chips |
| --- | --- |
| **Logic gates** | 74HC00, 02, 04, 08, 10, 11, 14, 20, 21, 27, 30, 32, 86, 132, 4002, 4075, 7266 |
| **Digital ICs** | Flip-flops 74HC73 and 74HC74, latch 74HC75, counters 74HC93 and 74HC4017, adder 74HC283, 7-segment decoder CD4511, shift registers 74HC165 and 74HC595, port expander PCF8574, the buffer 74HC125 and level shifters |
| **Timer ICs** | NE555 and NE556. They run at the speed that their resistors and capacitor give, as a clock or for a single pulse |
| **Analog and driver ICs** | Op-amp LM741, comparators LM393 and LM339, optocoupler 4N35, motor driver L293D. They take a little current for themselves. The LM741 gives 25 mA at most and doesn't reach its supplies, and the L293D keeps about 1 V at each side of a motor |

On an ESP32 board use any two pins for `Wire` and `SPI`, as on a real one.

## Power

| Board | USB gives | Other power inputs |
| --- | --- | --- |
| Arduino Uno | 5 V at 0.5 A | **VIN** at 7–12 V, or **5V** at 4.0–5.25 V |
| ESP32 DevKit V1, ESP32-S3 | 5 V at 2 A | **VIN** at 4.0–5.25 V, or **3V3** at 3.0–3.6 V |
| ESP32 DevKitC V4, ESP32-C3, ESP32-CAM on its USB base, XIAO ESP32-S3 Sense | 5 V at 2 A | **5V** at 4.0–5.25 V, or **3V3** at 3.0–3.6 V |
| micro:bit | 3.3 V at 0.12 A on its 3V pin | **3V** at 1.8–3.6 V |
| ATtiny85, 45, 25 | It has no USB | **VCC** at 2.7–5.5 V, from a supply or from another board's 5V or 3V3 pin |

- When the parts ask for more than USB can give, the voltage falls: LEDs dim, servos slow down and boards restart. Give the servos a **DC supply** and join its GND with the board's GND.
- A board with a good supply on one of these pins stays on when you plug USB in or out. Use only one of the pins at a time. A supply on **3V3** gives no 5 V, so 5 V parts there need USB too.
- A **DC supply** shows the current of the moment and the highest one since Play. When the circuit asks for more than its limits, it says so and its voltage falls, as when several motors start at once.
- What each part takes depends on what it does. These are typical values. Change them in **Properties**, and a board's under **Own current** in Inspector:

  | Part | Takes at 5 V |
  | --- | --- |
  | Relay, for each channel | 71.4 mA for the coil and 5 mA for its lights while it is on, nothing while off |
  | Hobby gearmotor 1:48 | 1.3 A as it starts or is held, 160 mA after about 100 ms |
  | DC motor | 1 A as it starts or is held, 100 mA after about 100 ms |
  | LCD with I²C | 80 mA for 20×4 with its backlight, 32 mA for 16×2 |
  | LED | (volts across the LED and its resistor − its forward voltage) / the resistor |
  | Arduino Uno | 50 mA |
  | ESP32 DevKit V1 and V4, ESP32-S3, XIAO ESP32-S3 Sense | 55 mA, an ESP32-CAM 80 mA and an ESP32-C3 35 mA |
  | micro:bit | 20 mA |
  | ATtiny85, 45, 25 | 5 mA |

- A part over its limits shows a warning, heats up and then breaks. It stays broken until **Reset** or **Stop**. One that is only above its rating is named on the **Diagnostics** tab, without a label on the map.
- A pin that gives more than 40 mA, a logic chip that gives more than 25 mA, and a 5 V signal at a 3.3 V pin have a warning too.
- A supply wired straight to ground takes the board down until that wire is gone.
- An input pin that nothing drives reads HIGH and LOW at random, as on a real board. A pull-up or pull-down resistor, or `INPUT_PULLUP`, holds it.
- The **AC supply** gives 0 to 250 V RMS at 1 to 400 Hz. The + and − on its wires change sides with it.
- A board also runs from a supply that you build, such as a bridge of diodes with a capacitor, a resistor and a Zener diode. It loads that supply as a real one does.
- While the circuit is stopped, the paler displays of the supplies show what they are set to. Scroll over a knob to change it by 0.1.
- A board with power lights its red LED, or its green one on the camera boards. **TX** and **RX** flicker while it sends and receives serial data: red on the Uno, green and blue on the ESP32-S3, one blue LED for both on the DevKit boards. The ESP32-C3 uses its RGB LED for that until your sketch lights it.

## WiFi, Firebase and Bluetooth

1. Place an ESP32 board and a **WiFi router** from **Components → Wireless**.
2. Join it in the sketch as you would at home: `WiFi.begin("Simulator", "12345678");`
3. Press **Play**. Inspector shows the board's address. When the sketch runs a web server, **Open page** on the router's card shows it in your browser.

The boards join **the network of your computer**: the router on the map takes the address and range of your real one, and each board gets a free address there. They reach your other devices, such as a broker on a Raspberry Pi. To open a board's page from your phone, choose **Let other devices in…** on the router's card. That needs an administrator's yes once in each session, and is undone when you close the Simulator. Some guest networks keep their devices apart, and then it cannot work. To use the name and password of your own WiFi in the sketch, set the router on the map to the same ones. Projects from before keep their own network until you switch on **Same network as this computer** in the router's settings.

A sketch with a web server or HTML files gets a blue **Web** tab beside Pins. **Preview** shows your page without a build, and **View** shows what the running board serves. Files in the sketch's `data` folder go into the board's flash as LittleFS.

The router passes the board on to the internet of your computer, so HTTPS, MQTT, time servers and a **Firebase** database work with the libraries and the address you would use on a real board. A sketch can also open its own network with `WiFi.softAP()`, and other boards can join it. Keep passwords and keys in Secret Keys and not in the sketch.

For Bluetooth Low Energy use the BLE library of the ESP32 core, or NimBLE. A **Bluetooth phone** on the map finds the board, and two boards can talk to each other.

A sketch with WiFi and Bluetooth together is often larger than the usual 1.25 MB. The simulator then compiles it with the partitions **Huge APP** and says so. Choose the same for the real board.

## Camera boards

The **ESP32-CAM** and the **XIAO ESP32-S3 Sense** see what the camera of your computer sees. Espressif's own camera library runs on them, so its example **CameraWebServer** works as it is:

1. Place the board and a **WiFi router**, and open the example's files as the board's sketch.
2. Take away the `//` before `CAMERA_MODEL_AI_THINKER` for the ESP32-CAM or `CAMERA_MODEL_XIAO_ESP32S3` for the XIAO, put `//` before the other model, and write the router's name and password.
3. Press **Play**. The blue **Web** tab shows the board's page with its pictures, its stream and its settings.

A sketch gets each picture in the size and the format that it asks for: JPEG, RGB565, YUV422 or grey, from 96×96 to 1600×1200. A JPEG is compressed in the sketch's own quality, and more when it does not fit the memory that the sketch has for it. **Inspector** shows the last picture, and you choose there which camera the boards see. Choose **Test picture** to keep yours off. Without a camera, or while another app uses it, the boards see the test picture too.

The camera is on only while a running sketch uses it, and off again after **Stop**. Its pictures go to the simulated board and nowhere else, unless the sketch sends them on.

- Both boards have an OV2640. With other pins in the sketch, `esp_camera_init` fails with `0x105`, as on a real board.
- The ESP32-CAM sits on its USB base (ESP32-CAM-MB), because the module alone has no USB. Unplug it to run the board from its **5V** or **3V3** pin. GPIO 4 lights the flash, and GPIO 33 the small red LED when it is LOW. GPIO 0 is also the camera's clock, and GPIO 16 belongs to the memory of the real board, so leave both free.
- On the XIAO, GPIO 21 lights the LED when it is LOW. `Serial` is the port on D6 and D7 here. On a real one it goes over USB, and those two pins are free.
- Manual exposure, gain, more saturation and the sensor's own registers are kept but change nothing. The card slots and the XIAO's microphone do not work, and MicroPython has no camera here.

## ESP32 and ATtiny

The ESP32 boards run in Espressif's QEMU emulator. DevKit V1, DevKitC V4, ESP32-S3 and the camera boards have digital pins, PWM and single ADC readings. So does the ESP32-C3, on every pin of its header; its analog pins are GPIO 0 to 4. A sketch lights NeoPixels on any of their pins, and the RGB LED on the ESP32-S3 and ESP32-C3 boards, with Adafruit NeoPixel, FastLED or the core's `rgbLedWrite`. WiFi, Bluetooth, I²C and SPI work in sketches that the simulator compiles, and not in a finished image. There are no pin interrupts, no classic Bluetooth and no ESP-NOW. Parts with fast signals on single pins, such as the DHT22, the HC-SR04, shift registers and the LCD without I²C, need an Uno; Inspector says so.

To let two boards talk, join their GND pins and connect each TX to the other's RX: D1 and D0 on the Uno, GPIO 1 and 3 on the ESP32, GPIO 43 and 44 on the ESP32-S3, GPIO 21 and 20 on the ESP32-C3. `Serial1` and `Serial2` work on the pins that the sketch gives them. Both sketches need the same baud rate; the **Serial** page says when they differ, when GND is missing, or when TX meets TX. On the Uno, `SoftwareSerial` works on other pins up to 57600 baud, with another Uno or an ESP32. A board can also hear itself, with its TX wired to its RX. On an ESP32-S3 or ESP32-C3, compile with **USB CDC On Boot** disabled.

A bare ATtiny has no USB, so an **Arduino Uno R3** programs it, as on a real bench:

1. Wire D10 → **RESET**, D11 → **PB0**, D12 → **PB1**, D13 → **PB2**, 5V → **VCC** and GND → **GND**. The chip's **Program** page in **MCU** ticks off what is there.
2. Press **Put ArduinoISP on the Uno**. This is Arduino's own programmer sketch, and the Uno's sketch stays in the project.
3. Press **Open its sketch at the Uno**, write the chip's sketch and press **Compile & Upload**. **Upload to** above the sketch switches between the Uno and its chips.

The program goes over the four wires and is read back, so a missing wire shows here too. The chip keeps it without power and in the saved project. The Uno can then run another sketch, or go. On a real Uno, put 10 µF between RESET and GND once ArduinoISP is on it.

The ATtiny runs at 16 MHz from its internal PLL, as ATTinyCore sets it up. For a real chip choose **16 MHz (PLL)** there and burn its bootloader once. A sketch calls the pins 0 to 4 (PB0 to PB4), and PB5 is RESET. `analogWrite` works on 0, 1 and 4, `analogRead` on A1 (PB2), A2 (PB4) and A3 (PB3), `Wire` on 0 (SDA) and 2 (SCL), and `SPI` on 0 (in), 1 (out) and 2 (clock). `Serial` sends on 0 and listens on 1. It has no USB, so wire it to another board whose sketch passes the text on.

## micro:bit

Place it alone, with wires on its pads 0, 1, 2, 3V and GND, or with its breakout, which has every pin. It is version 1 of the board, and it runs Arduino C++, its own C++ and MicroPython. Pins 0 to 4 and 10 also measure with `analogRead`. The gray ones on the breakout are used by the board itself: 3, 4, 6, 7, 9 and 10 by the display, 5 and 11 by the buttons, and 19 and 20 are the I²C lines, where its motion sensor and compass answer. `SPI` works on 13, 14 and 15, and `Serial` goes over USB.

While the simulation runs, press **A** and **B** on the board, or right-click one to keep it down. `display.show()` in MicroPython and `uBit.display` in its own C++ light the display. An Arduino sketch does it with Adafruit's microbit library, or by itself: rows 26 to 28 HIGH, columns 3, 4, 10, 23, 24, 25, 9, 7 and 6 LOW. Arduino libraries that only know AVR chips, such as Servo, do not compile for it. Two micro:bits on the map hear each other's radio, with `import radio` or `uBit.radio`. Its Bluetooth and MakeCode are not there.

[examples](examples/) has sketches and ESP32 images to try.

## When something goes wrong

- Setup writes `setup.log` in `SIMULATOR/.runtime/linux-amd64` on Linux and in `%LOCALAPPDATA%\Naph\MCU Simulator\windows-amd64` on Windows. **Show log** in the setup window shows the same.
- Deleting that folder makes the next start install everything again. Your projects are not in it.
- `MCU_SIM_EDITOR=plain` replaces the code editor with a simple one, for a computer with little memory.

## Changing the simulator

Start with [AGENTS.md](AGENTS.md). It leads to a map of the code, the rules the simulator follows and the tests.

Some of the component drawings come from [Wokwi Elements](https://github.com/wokwi/wokwi-elements) under the [MIT license](../src/assets/simulator_models/COMPONENTS/WOKWI-LICENSE). The ESP32 emulators are [Espressif's QEMU](https://github.com/espressif/qemu) under the GPL, built by [build-qemu.sh](build-qemu.sh) with [this change](esp32-gpio.patch). [MicroPython](https://github.com/micropython/micropython) for them is built by [build-micropython.sh](build-micropython.sh), and the micro:bit's [own runtime](https://github.com/lancaster-university/microbit-dal) by [build-microbit.sh](build-microbit.sh). Both are under the MIT license.
