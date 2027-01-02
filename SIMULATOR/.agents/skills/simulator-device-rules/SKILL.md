---
name: simulator-device-rules
description: The owner's own decisions about displays, WiFi and Bluetooth in MCU Simulator, such as the LCD, the TFT and its speed, the router and the phone, each with their words, the code and the test that holds it. Read before any change to those, and add new decisions about them here.
---

# What the owner decided about displays and the radio

This is a part of `simulator-user-rules`. The same goes here: only the owner can change a rule, the newest word wins, and every rule has the same lines.

### The LCD works with and without the I2C board

- **Asked:** 2026-12-25, "Make the LCD work for both with or without I2C, see '.../src/assets/simulator_models/COMPONENTS/LCD' for the svg reference and rework it so it can be usable on the simulator."
- **Where:** `sim/parts/displays.py::Hd44780Part` and `sim/parts/displays.py::I2cLcdPart`, drawn by `gui/canvas_items.py::LcdItem`.
- **Guard:** `selftest/test_components.py::test_sketch` and `selftest/test_components.py::test_display_pins`.
- **Ours:** the I2C board is a PCF8574 with the addresses 0x20 to 0x27 and 0x38 to 0x3F, with a backlight.

### The camera boards see with this computer's camera

- **Asked:** 2027-01-02, "I want to add new two components: - Xiao ESP32-S3 Sense (This comes with a camera) - ESP32 Camera Module", and "Use the actual desktop pc camera and compressed it if needed for the ESP32 Camera/s to work and render it. Rework the model so it can work on the Simulator."
- **Where:** `gui/pc_camera.py::PcCamera` has the camera, `sim/camera.py::Camera` the sensor, `esp32_link/camera.c` the sketch's end, and `gui/inspector.py::BoardPanel.show_camera` the choice and the last picture.
- **Guard:** `selftest/test_camera.py::check_pictures`, `selftest/test_camera.py::check_one_camera` and, with the compiler, `selftest/test_camera.py::check_sketch` and `selftest/test_camera.py::check_server`.
- **Ours:** the camera is on only while a running sketch uses it. A test picture takes its place when there is none, when it is in use, or when somebody chooses it. The ESP32-CAM stands on its USB base, because the module has no USB. No test may open a real camera.

### There is a DHT11 beside the DHT22, and each has its own limits

- **Asked:** 2026-12-25, "add DHT11 - well for some reason I really don't know how they perform differently but I think it is good have both 11 and 22 for different specifications of components so user can compare."
- **Where:** `sim/parts/sensors.py::Dht11Part` and `sim/parts/sensors.py::Dht22Part`. `gui/panels.py::PartsPanel._make_card` shows what each one measures and what it tells the sketch.
- **Guard:** `selftest/test_components.py::test_dht_limits`, and `selftest/test_components.py::test_sketch` with the DHT11's own sketch.
- **Ours:** both take the same air, from −40 to 80 °C, so the DHT11 can be seen at its limits. It answers only after the long start pulse that its library sends. Asked too soon, both repeat their last reading. The accuracy is written on the card and not simulated.

### The GMT130-V1.0 display works, and its libraries come with setup

- **Asked:** 2026-12-25, "add the 'GMT130-V1.0' with 'Driver IC: ST7789', and it only means that on this will now included on bootstrap download just like how ArduinoOTA includes on bootstrap for both main and lite flashers."
- **Where:** `sim/parts/displays.py::TftPart`, `sim/spi.py::SpiBus`, and `../src/modules/default_board_folders.py::ensure_default_libraries` for the download.
- **Guard:** `selftest/test_components.py::test_sketch` and `../direct/verify_default_board_folders.py`.
- **Ours:** ST7789 AVR and Adafruit's ST7789 library with the two it needs, one release each. Resources can update them.

### The TFT shows pictures in real time, with its refresh rate and FPS

- **Asked:** 2026-12-25, "The GMT display refresh-rate were so slow, it should be real-time fast when used on ESP32-S3. Fix and it should work as intended, even on MCU this TFT also has a FPS and Refresh Rate."
- **Where:** `esp32_link/link.c` sends many transfers in one frame, `sim/parts/displays.py::TftPart.write` takes whole runs of pixels, and `sim/parts/displays.py::TftPart.fps` counts new pictures.
- **Guard:** `selftest/test_components.py::test_display_speed` and `selftest/test_radio.py::main`.
- **Ours:** the card shows the refresh rate that the sketch sets in the chip, 60 Hz at first, and how many different pictures reached the glass in the last second. The speed of a sketch is that of its library: one byte at a time is slow on a real board too.

### SD cards keep their files, on the Uno and on every ESP32 board

- **Asked:** 2026-12-26, "Add an SD card module (SPI) for the Uno and the ESP32 boards. The user chooses 4 to 128 GB and the drive or folder. The card is one file that grows as it's used, formatted as FAT32, with a check of the free space. It keeps its files after Stop.", and the same day, "along with its SVG add another folder named 'storage' and that where will be the SD storage will be by default BUT user can interact with it and change the storage path usage directory."
- **Where:** `sim/parts/storage.py::SdModulePart`, `sim/card_image.py::CardImage` and `gui/panels.py::FolderField`. Where the file is by default is the next rule.
- **Guard:** `selftest/test_more_parts.py::test_sd_card`, and `selftest/test_esp32.py::check_card_and_touch` for the ESP32 boards.
- **Ours:** each size of a card has its own file, so going back to a size brings its files back. A drive with less than 300 MB left takes nothing more, and the card says so. Two modules, or two windows, cannot use one card at the same time. An app in a folder that the account cannot write to keeps its cards in Documents.

### The files of parts live in the project, in .components

- **Asked:** 2026-12-27, "I have decided to move the SD card folder inside the specific sketch that the user working on", and "THE SD CARD FOLDER INSIDE WILL BE '<SIMULATOR-FOLDER>/.components/sd_card' and of course you can use it for the others so maybe having a cache or reserve storage to use for them make this easier and optimized." This replaces the storage folder of 2026-12-26 as the default.
- **Where:** `sim/part_files.py::PartFiles`, one for each window, and `sim/parts/storage.py::CardSlot.usual_folder`.
- **Guard:** `selftest/test_more_parts.py::test_part_files`.
- **Ours:** a part that keeps another kind of file uses its own folder in .components. A project without a folder uses the reserve, `sim/card_image.py::STORAGE` for cards. What it made there moves into the project after the save, with the next Play. A card from before is copied at its first use, and the old file stays, since another project may use it. A folder that the person chose is left alone. The Cloud does not take these files.

### A touch TFT with a slot for a card

- **Asked:** 2026-12-26, "So I want to add this too, for touch screen TFT experience. Make the touch screen work and the SD card as well. Don't do the BACK, just the front."
- **Where:** `sim/parts/touch_display.py::TouchTftPart` and `gui/storage_items.py::TouchTftItem`.
- **Guard:** `selftest/test_more_parts.py::test_touch_tft`, `selftest/test_wiring.py::check_added_parts` and `selftest/test_esp32.py::check_card_and_touch`.
- **Ours:** the red 2.8 inch board with an ILI9341 and an XPT2046. A press on the glass is a finger while the circuit runs. The touch layer gives the values of a real one, 240 to 3860, so a sketch needs `map()` as on a bench. The backlight is dark until LED gets 3.3 V.

### NeoPixels work on every ESP32 board, with the one on the board itself

- **Asked:** 2026-12-26, "Improve the NeoPixel for ESP32-S2/S3 series - NeoPixel should work now on board with full RGB NeoPixel support."
- **Where:** `esp32-gpio.patch`, `gui/esp_session.py::EspSession.pixels` and `sim/engine.py::SimulatorEngine.esp_pixels`.
- **Guard:** `selftest/test_esp32.py::check_pixels`.
- **Ours:** single lights, rings and strips on any output pin, one behind the other, and the RGB LED on GPIO48 of the ESP32-S3 and GPIO8 of the ESP32-C3. They light with Adafruit_NeoPixel, FastLED and the core's own `rgbLedWrite`. There is no ESP32-S2 board, because Espressif's emulator does not have that chip.

### An ESP32 has WiFi and Bluetooth

- **Asked:** 2026-12-25, "I want to work on the ESP32 using the simulator to control a firebase database. Please think this through and decide what is the best route - this only means that we need a wifi component on our simulator and it should be configurable, along with that please add BLE too".
- **Where:** `sim/parts/wireless.py::WifiRouterPart`, `sim/parts/wireless.py::BlePhonePart`, `sim/esp_link.py::Air`, `sim/network.py::Host`, `sim/bluetooth.py::Controller` and `esp32_link/link.c`. See `simulator-sketches`.
- **Guard:** `selftest/test_radio.py::main` and `selftest/test_esp32.py::check_radio`.
- **Ours:** the router's name, password, channel, signal, address and internet are properties, and change while it runs. A board without a router in range finds no network, as on a bench. The router passes the boards on to the internet of this computer, and never to services that only this computer sees. I2C and SPI displays work on the ESP32 boards through the same link.

### The boards are in the person's own network

- **Asked:** 2026-12-27, "Critical: How can we work on this wifi network so the address will align with the users actual router host and network?"
- **Where:** `sim/lan.py::current` reads this computer's network, `sim/network.py::Host` hands out its free addresses, and `sim/lan.py::Gate` with `sim/lan_helper.py` lets other devices in. `sim/parts/wireless.py::WifiRouterPart` has **Same network as this computer**.
- **Guard:** `selftest/test_radio.py::test_real_network`.
- **Ours:** a board gets an address that nobody answers to, reaches the devices of that network and the internet, and needs no rights for it. Other devices reach a board only after **Let other devices in…** on the router's card, because the computer then answers for one more address, and that needs an administrator's yes for each session. The helper takes everything back when the Simulator closes, also after a crash. Projects from before keep their own 10.10.0.1 network until the person switches this on. The router's name and password are settings, since no system gives the real password away.

### A web app has a Web page in its board's tabs, with Preview and View

- **Asked:** 2026-12-27, "if the user or the app detected that the user was working on a webapp via MCU - please do add an HTML Viewer (Preview and View) just like on MCU Flasher MAIN", and "the HTML Viewer should be inside the MCU Specific board and change the color of the tab since it will only visible/exist if the user was working on WEB APP via MCU."
- **Where:** `gui/web_page.py::WebPage`, which is MCU Flasher's own viewer, `gui/web_page.py::is_web_app` and `gui/web_bundle.py::add_web_bundle`.
- **Guard:** `selftest/test_esp32.py::check_web_page`.
- **Ours:** the tab is the last one and blue. It is there while the board is an ESP32 and its sketch has HTML pages or starts a web server. Preview shows the project's page without a build. View shows what the running board serves, at its own address, through `sim/esp_link.py::Air.proxy`. The Web Bundle of the sketch goes into the flash as LittleFS with each build.

### The Bluetooth phone is large and lists every Bluetooth device

- **Asked:** 2026-12-25, "What does the BLUETOOTH PHONE does? Can you just make it display every bluetooth available on the screen? For example ESP32-S3 has a BLE therefore BLUETOOTH PHONE will list down it." And: "Resize the phone much larger." On 2026-12-26, with a picture of two boards that said On, but not advertising: "the phone detects the BLE was On on MCUs, instead of displaying not advertising can you just make it connected to another mcu and display where it is and such."
- **Where:** `sim/bluetooth.py::Phone`, `sim/parts/wireless.py::BlePhonePart.nearby`, `gui/canvas_items.py::PhoneItem` and `gui/wireless.py::PhoneCard`.
- **Guard:** `selftest/test_radio.py::main`, `selftest/test_wiring.py::check_phone_screen` and `selftest/test_assistant.py::check_session`.
- **Ours:** it searches all the time while the circuit runs and lists each device by name and signal, on its screen and on its card. A tap connects, to read, write and listen to the values, as a scanner app does. A board that is connected names the other one. Otherwise it says that it searches, or that it is on and not connected. Only the sketches connect two boards.

### The router's page button is there only when there is a page

- **Asked:** 2026-12-25, about the router's card, "this open page does not do anything then do something or remove it."
- **Where:** `sim/esp_link.py::Air._look_for_pages` knocks on port 80 of each board, and `gui/wireless.py::RouterCard` shows the button.
- **Guard:** `selftest/test_radio.py::main` and `selftest/test_esp32.py::check_radio`.
- **Ours:** it opens the page in the person's browser. A board without a web server has no button.
