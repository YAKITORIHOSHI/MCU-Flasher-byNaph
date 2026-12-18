---
name: wifi-ota
description: "Upload to an ESP32 or ESP8266 over Wi-Fi (ArduinoOTA, or WebREPL for MicroPython), always with an upload password, read its logs and send it commands from Serial Monitor over Wi-Fi, and split its output into <LOGS#Name> logs; use when a board runs away from the computer, such as on its own power supply."
---

# Wi-Fi boards: upload, monitor and command them without a cable

Use this when a board runs away from the computer, for example on its own power supply, and the user wants to
update it, read its status or logs, or send it commands. A board on its USB cable needs none of this: see
`serial-monitor-output`.

**A Wi-Fi (OTA) sketch always has an upload password, in both languages.** Whenever a sketch takes
uploads over Wi-Fi, give it one: `ArduinoOTA.setPassword()` in an Arduino sketch, `webrepl.start(password=...)`
or a `webrepl_cfg.py` with `PASS = "..."` in a MicroPython sketch. Without one, anyone on the network can replace
the firmware, and MicroPython does not start WebREPL at all. Never invent it: leave a placeholder the user fills
in, and keep the same password in every later sketch, because MCU Flasher saves it for that board after the
first upload and asks again only when the board refuses it.

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

**What the board needs, uploaded once over USB**

- An ESP32-family or ESP8266 board with an Arduino sketch. Use the board core's own `WiFi.h` (`ESP8266WiFi.h` on
  ESP8266) and `ArduinoOTA.h`: a downloaded ArduinoOTA 1.x or WiFiEspAT library shadows them and breaks the build.
- Join the user's 2.4 GHz network in `setup()`. Never invent credentials: leave placeholders the user fills in.
- Call `ArduinoOTA.setHostname()` and `ArduinoOTA.setPassword()` (always: see the password rule above), then
  `ArduinoOTA.begin()` once Wi-Fi is up and `ArduinoOTA.handle()` on every `loop()` pass. Keep the loop free of
  long `delay()` calls: time work with `millis()`.
- Keep a partition scheme with two app slots (the default ones have them). "Huge APP / No OTA" cannot take a
  Wi-Fi upload.
- Every later sketch must keep the same network, its password and ArduinoOTA. MCU Flasher warns before a Wi-Fi
  upload that would drop them; without them the next upload needs the USB cable again.

**Upload and monitor over Wi-Fi**

- A board running ArduinoOTA announces itself on the network. In **Controls** its port reads
  "<name> (Wi-Fi OTA)" with its IP address. Select it and **Upload** sends the firmware over Wi-Fi; MCU Flasher
  asks for the OTA password when the board has one. **Reset** needs the USB port.
- With that port selected, **Serial Monitor** connects to TCP port 5000 on the board instead of a serial port,
  with no baud rate and no reset lines. **Send** writes the typed line with the selected line ending. The monitor
  reconnects every few seconds after the board restarts or drops off Wi-Fi.
- The board answers there only if its sketch serves port 5000. So for "how do I see the status of a board that
  now runs on its own power supply?": add the server below and upload it once (over USB, or over Wi-Fi if the
  running sketch already has ArduinoOTA). Then select the board's Wi-Fi port in **Serial Monitor**, connect,
  and send `STATUS`.
- Serial Monitor reading "No monitor server" (the Wi-Fi mark: "Online over Wi-Fi; its sketch serves no Serial
  Monitor") means the board is up and Wi-Fi uploads reach it, but the running sketch serves nothing on port 5000.
  It is not a lost connection: add the server below and upload once.

**Serve Serial Monitor on port 5000**

- One `WiFiServer` on port 5000 and one client. A new connection replaces the old one, so a stale socket never
  locks the user out.
- Print every log line through one `Print` class that writes to `Serial` and to the client, so USB and Wi-Fi
  show the same output. Keep the last few dozen lines in RAM and replay them to a new connection, so start-up
  messages show without a reset.
- Read commands from `Serial` and from the client up to `'\n'`, ignore `'\r'`, bound the length, trim, and
  compare without case. Answer every command with one message that starts with `OK` or `ERR`. Offer `HELP`, and a
  `STATUS` that reports uptime, IP address, signal strength, free heap and the sketch's own readings.
- Port 5000 and the board's web page have no password: anyone on that network can send commands. Say so, and
  keep commands that move hardware or change settings behind a check the user chooses.
- A client that stops reading can hold up a write. In a long-running sketch, skip lines while the socket is not
  writable instead of waiting.

```cpp
#include <WiFi.h>         // ESP8266: <ESP8266WiFi.h>
#include <ArduinoOTA.h>

#define LOG_SETUP "<LOGS#Setup>"         // a message goes between two copies of its log's tag
#define LOG_SENSORS "<LOGS#Sensors>"
#define LOG_STATUS "<LOGS#!Status!>"     // a global log: every log's view shows its messages
const char *WIFI_SSID = "your-network";      // the user fills in both
const char *WIFI_PASSWORD = "your-password";
const char *OTA_PASSWORD = "your-ota-password";  // Wi-Fi uploads ask for it: the user sets it
const uint8_t KEPT = 32;                     // recent lines replayed to a new monitor

WiFiServer monitorServer(5000);              // MCU Flasher's Wi-Fi Serial Monitor connects here
WiFiClient monitorClient;
String recent[KEPT];
uint8_t nextLine = 0;
String serialCommand, wifiCommand;

// Prints to USB Serial and, a line at a time, to the Wi-Fi monitor.
class MonitorLog : public Print {
 public:
  size_t write(uint8_t c) override {
    Serial.write(c);
    if (c == '\n') {
      if (monitorClient.connected()) monitorClient.println(line);
      recent[nextLine] = line;
      nextLine = (nextLine + 1) % KEPT;
      line = "";
    } else if (c != '\r' && line.length() < 160) {
      line += (char)c;
    }
    return 1;
  }
  using Print::write;

 private:
  String line;
} logOut;

// A new connection replaces the old one and first receives the recent log.
void acceptMonitor() {
  WiFiClient incoming = monitorServer.accept();
  if (!incoming) return;
  monitorClient.stop();
  monitorClient = incoming;
  for (uint8_t i = 0; i < KEPT; i++) {
    const String &old = recent[(nextLine + i) % KEPT];
    if (old.length()) monitorClient.println(old);
  }
}

// One command per line; every reply starts with OK or ERR.
void runCommand(String command) {
  command.trim();
  command.toUpperCase();
  if (command == "STATUS") {
    logOut.printf(LOG_SETUP "OK up %lu s, IP %s, signal %d dBm, free heap %u bytes" LOG_SETUP "\n",
                  (unsigned long)(millis() / 1000), WiFi.localIP().toString().c_str(), (int)WiFi.RSSI(),
                  (unsigned)ESP.getFreeHeap());
  } else if (command == "HELP") {
    logOut.println(LOG_SETUP "OK commands: STATUS, HELP" LOG_SETUP);
  } else if (command.length()) {
    logOut.printf(LOG_SETUP "ERR unknown command %s" LOG_SETUP "\n", command.c_str());
  }
}

void readCommands(Stream &in, String &pending) {
  while (in.available() > 0) {
    char c = in.read();
    if (c == '\n') {
      runCommand(pending);
      pending = "";
    } else if (c != '\r' && pending.length() < 80) {
      pending += c;
    }
  }
}

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);      // rejoins by itself after a drop
  ArduinoOTA.setHostname("garden-sensor");
  ArduinoOTA.setPassword(OTA_PASSWORD);      // every Wi-Fi upload needs it
  logOut.println(LOG_SETUP "Joining Wi-Fi" LOG_SETUP);
}

void loop() {
  static bool online = false, linked = false;
  if (linked != (WiFi.status() == WL_CONNECTED)) {  // Wi-Fi changes stay in sight in every log
    linked = !linked;
    logOut.print(linked ? LOG_STATUS "Wi-Fi up at " : LOG_STATUS "Wi-Fi lost, rejoining");
    if (linked) logOut.print(WiFi.localIP());
    logOut.println(LOG_STATUS);
  }
  if (!online && linked) {                         // start the network services once Wi-Fi is up
    online = true;
    ArduinoOTA.begin();
    monitorServer.begin();
  }
  if (online) {
    ArduinoOTA.handle();                           // often, so a Wi-Fi upload is answered
    acceptMonitor();
    readCommands(monitorClient, wifiCommand);
  }
  readCommands(Serial, serialCommand);
  static uint32_t lastReading = 0;
  if (millis() - lastReading >= 2000) {            // a timer, never a long delay()
    lastReading = millis();
    logOut.printf(LOG_SENSORS "signal %d dBm" LOG_SENSORS "\n", (int)WiFi.RSSI());  // the sketch's readings here
  }
}
```

**Separate logs instead of baud rates**

A Wi-Fi monitor has no baud rate, and a serial port has only one. To keep setup and status apart from sensor
readings, put each message between two copies of its log's tag, as `LOG_SETUP` and `LOG_SENSORS` do above. The
monitor's **Logs** list, in place of the baud rate on the board's Wi-Fi port and beside it over USB, shows
**All logs**, each message after its name as `[Sensors] signal -61 dBm`, or one log at a time, named from the
tags written in the sketch. `LOG_STATUS` is a global log, `<LOGS#!Status!>`: whichever log the user watches, its
Wi-Fi changes show there too. The rules are in `serial-monitor-output`.

### MicroPython

A MicroPython board uploads and prints over Wi-Fi through MicroPython's own WebREPL (TCP port 8266).

**What the board needs, uploaded once over USB:** a Wi-Fi connection and its printed address. A sketch without a
`boot.py` (and without `webrepl` in its files) gets MCU Flasher's own `boot.py`, which starts WebREPL with a password
MCU Flasher keeps: `main.py` then only joins Wi-Fi and prints its address. A sketch with its own `boot.py` starts
WebREPL there; joining Wi-Fi in `boot.py` too keeps the board reachable whatever `main.py` does:

```python
import network, time, webrepl

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect("SSID", "Wi-Fi password")
for _ in range(100):  # Up to 10 s
    if wlan.isconnected():
        break
    time.sleep_ms(100)
webrepl.start(password="your-pass")  # the user sets it: 4 to 9 characters
```

- The port list shows the board as **MicroPython board (Wi-Fi WebREPL)** without a cable: MCU Flasher and MCU
  Lite sweep this computer's private /24 networks for port 8266 (`webrepl.find_on_lan`: two networks at most,
  32 probes at a time; MCU Flasher's port monitor sweeps at most once a minute and asks remembered boards on
  every pass), and a printed address
  (`webrepl.start` prints `WebREPL server started on http://<address>:8266/`) or a remembered board also counts;
  select it and Upload. MCU Flasher tries the password it saved for that board, then the one the sketch's
  files set, then its own `boot.py` password, and asks only when the board refuses them all; the one that works
  is kept in the computer's credential store.
- MCU Flasher's `boot.py` password belongs to one computer. For Wi-Fi uploads from several computers, give the
  sketch a `webrepl_cfg.py` with `PASS = "..."` (4 to 9 characters): every computer's `boot.py` then uses it.
- **How MCU Flasher talks to the board over Wi-Fi:** one TCP connection to WebREPL on port 8266 carries the
  upload, Serial Monitor's output and **Send**. WebREPL joins the board's console, so whatever the sketch prints
  reaches the monitor, and each line typed in **Send** arrives on the sketch's `sys.stdin`, exactly as over USB:
  the sketch needs no server of its own for this (`read_command()` in `serial-monitor-output`). Its own servers,
  such as a web page on port 80, use other ports, never 8266.
- With that port selected the monitor has no baud rate; its **Logs** list works as over USB (see `serial-monitor-output`).
  WebREPL serves one session at a time: while a browser's WebREPL page or another tool holds it, the board
  closes MCU Flasher's connection before asking for the password. MCU Flasher closes its own Serial Monitor
  before an upload; for anything else, close that session or press the board's Reset button.
- Upload stops the sketch with Ctrl-C over WebREPL as over USB: keep the main loop short and interruptible (see
  `serial-monitor-output`), or Wi-Fi uploads never get in. Over USB it repeats Ctrl-C and, if needed,
  restarts the board as esptool does (RTS on EN) to stop it while `boot.py` runs.
- Firmware flashing (**MicroPython Firmware**) always uses the USB port.
- Keep the Wi-Fi credentials and WebREPL password in `boot.py` (or a `secrets.py` it imports), never in printed
  output. A board whose `boot.py` joins Wi-Fi still answers when `main.py` crashes.
- A page the board serves opens in **HTML Preview** › **View** (see `html-preview`).
- Name its printed logs by wrapping each message, `print("<LOGS#Name>message<LOGS#Name>")`, or
  `<LOGS#!Name!>` for a global log every log shows (see `serial-monitor-output`); over USB each message shows as
  `[Name] message`.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
