---
name: html-preview
description: "Write an ESP web page (web server, dashboard, Wi-Fi control page) in the sketch's Web Bundle (data/index.html, style.css, app.js), never in the .ino, a header or a .cpp; HTML Preview shows it before upload, the board serves it, and View opens the running page."
---

# Web pages for ESP boards and HTML Preview

MCU Flasher's **HTML Preview** tab has two modes. **Preview** renders the sketch's web page offline, before any
upload. **View** opens the running board's page by its IP address. Use a board with Wi-Fi (ESP32 family,
ESP8266, Arduino UNO R4 WiFi, Raspberry Pi Pico W) and check it with `mcu-sketch-target`.

## Every web page goes in the Web Bundle

When the user asks for a web page, web server, dashboard or Wi-Fi control page, build it in the sketch's **Web
Bundle**: `data/index.html`, `data/style.css` and `data/app.js`. While `data/index.html` does not exist, first
run `mcu-flasher web-bundle` (`mcu-flasher-buttons`): MCU Flasher creates the three files from its template, an
animated welcome page, and opens them in the editor. Then write the user's page in them, in its place.

- Never put the page's HTML, CSS or JavaScript in the `.ino`, a header, a `.cpp` or a `.py` file: no `PROGMEM` or
  raw-string pages and no HTML in `server.send(...)`. Sketch code only serves the files in `data/` and answers the
  page's requests, such as the routes that read sensors or switch GPIO pins.
- Keep every file the page uses directly in `data/` (more pages too, such as `settings.html`) and link them with
  relative URLs. Upload writes `data/` to the board after the firmware: an ESP32's or ESP8266's LittleFS for
  Standard Arduino, the board's `/data` folder for MicroPython.

## Make a page that works in Preview and on the board

- Preview shows each `.html` file in `data/` with the stylesheets and scripts it links from `data/` put inline
  (`<link rel="stylesheet" href="style.css">`, `<script src="app.js"></script>`), unsaved editor text included.
  It loads nothing else: CDN scripts, stylesheets, fonts and images never load, and a board in access-point mode
  has no internet either. Use inline SVG or `data:` images.
- Preview also blocks `fetch`, XHR, WebSocket, EventSource, form submission, iframes and workers. Draw the
  complete layout with placeholder values first. Then load live values with `fetch` from relative URLs such as
  `/api/state`, send actions with `fetch(..., {method: "POST"})`, and catch failures, so Preview shows the whole
  page and the board fills it in.
- Keep the bundle small (tens of KiB) and usable on a phone.

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

### Standard Arduino: serve data/ and control the hardware

The sketch serves the Web Bundle from LittleFS and adds one route for each thing the page reads or controls:

```cpp
#include <WiFi.h>
#include <WebServer.h>
#include <LittleFS.h>

WebServer server(80);
const int LED_PIN = 2;  // <start-%LED%OUTPUT%RESISTOR#220%-end>

void sendLed() { server.send(200, "text/plain", digitalRead(LED_PIN) ? "on" : "off"); }

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  LittleFS.begin(true);  // Upload writes data/ here after the firmware.
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) delay(250);
  server.on("/api/led", HTTP_GET, sendLed);
  server.on("/api/led", HTTP_POST, [] { digitalWrite(LED_PIN, !digitalRead(LED_PIN)); sendLed(); });
  server.on("/", HTTP_GET, [] {
    File page = LittleFS.open("/index.html", "r");
    server.streamFile(page, "text/html");
    page.close();
  });
  server.serveStatic("/", LittleFS, "/");  // style.css, app.js and every other file in data/
  server.begin();
  Serial.print("http://");
  Serial.println(WiFi.localIP());
}

void loop() { server.handleClient(); }
```

- `/api/led`, answered with `on` or `off`, is the route the template's `data/app.js` calls. Keep the page's
  requests and the sketch's routes in step, and read or switch the hardware only in those routes.
- Call `server.handleClient()` often: no long `delay()` in `loop()`. On ESP8266 use `<ESP8266WiFi.h>` and
  `<ESP8266WebServer.h>` (`ESP8266WebServer server(80);`) and `LittleFS.begin()`. Keep a web server library the
  sketch already uses; ESPAsyncWebServer serves the bundle with
  `server.serveStatic("/", LittleFS, "/").setDefaultFile("index.html");`.
- MCU Flasher writes `data/` only to an ESP32 or ESP8266. Only another Wi-Fi board (Arduino UNO R4 WiFi,
  Raspberry Pi Pico W) keeps its page in the sketch: one raw string in `src/h/web_page.h`, such as
  `const char INDEX_HTML[] PROGMEM = R"rawliteral(<!doctype html>...)rawliteral";`, which Preview lists as
  `INDEX_HTML`.

### MicroPython

### MicroPython: serve /data and control the hardware

Upload copies `data/` to the board's `/data` folder. `main.py` (or a module it imports) serves those files and
answers the page's requests:

```python
import socket
from machine import Pin

led = Pin(2, Pin.OUT)
TYPES = {"html": "text/html", "css": "text/css", "js": "application/javascript", "json": "application/json"}


def answer(client):
    method, path = client.recv(1024).decode().split(" ")[:2]
    if path == "/api/led":
        if method == "POST":
            led.value(not led.value())
        client.send("HTTP/1.0 200 OK\r\nContent-Type: text/plain\r\n\r\n" + ("on" if led.value() else "off"))
        return
    name = "/data/index.html" if path == "/" else "/data" + path
    if ".." in path:  # Never a file outside /data, such as main.py.
        raise OSError("refused")
    with open(name, "rb") as page:
        client.send("HTTP/1.0 200 OK\r\nContent-Type: %s\r\n\r\n" % TYPES.get(name.rsplit(".", 1)[-1], "text/plain"))
        chunk = page.read(1024)
        while chunk:
            client.send(chunk)
            chunk = page.read(1024)
```

- Accept each client from a `socket` bound to port 80 (or use a web framework already on the board), call
  `answer(client)`, send `HTTP/1.0 404 Not Found` when it raises `OSError`, and close each client socket.
- `/api/led`, answered with `on` or `off`, is the route the template's `data/app.js` calls. Keep the page's
  requests and the sketch's routes in step, and read or switch the hardware only in those routes.
- Print the address after `network.WLAN(network.STA_IF)` connects: `print("http://" + wlan.ifconfig()[0])`.

## Open the running page

- Never invent Wi-Fi credentials. Use clearly named placeholders the user fills in, such as `WIFI_SSID` and
  `WIFI_PASSWORD`, and keep them out of the page.
- Print the page address once Wi-Fi is up (see the example above; in access-point mode it is usually
  `http://192.168.4.1`). Clicking a private-network address in **Serial Monitor** opens it in **HTML Preview** ›
  **View**. The user can also type the IP address there. Selecting a Wi-Fi (OTA) board's port opens its page in
  **View** at once, even when the open sketch (a Ghost Sketch, for example) has no HTML; **Preview** then stays
  grayed out.
- **View** keeps the board's page loaded, and running its own refreshes, while the user switches to **Preview**
  or to another workbench tab; only a new address replaces it.
- Check the page in **Preview** after each edit. The user then runs **Compile** and **Upload**. For a board away
  from the computer, `wifi-ota` covers uploading to it and reading its logs over Wi-Fi.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
