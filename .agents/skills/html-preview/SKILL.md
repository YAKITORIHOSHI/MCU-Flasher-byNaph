---
name: html-preview
description: "Write an ESP web page (web server, dashboard, Wi-Fi control page) that MCU Flasher's HTML Preview shows before upload and the board serves; open the running page in View."
---

# Web pages for ESP boards and HTML Preview

MCU Flasher's **HTML Preview** tab has two modes. **Preview** renders HTML found in this sketch's source, offline
and before any upload. **View** opens the running board's page by its IP address. Use a board with Wi-Fi (ESP32
family, ESP8266, Arduino UNO R4 WiFi, Raspberry Pi Pico W) and check it with `mcu-sketch-target`.

## Where Preview finds a page

- It reads the sketch's root `.ino`, `.h`, `.hpp`, `.c`, `.cc`, `.cpp`, `.cxx`, `.py` and `.txt` files (up to 64
  files, 512 KiB each), including unsaved editor text. Subfolders, `.html` files and a `data/` filesystem folder
  are not read: keep each page in a root source file.
- A page is a string literal that contains HTML tags. Preview lists it by the variable it is assigned to, with
  its line. A root `.txt` file that starts with HTML is one page named after the file.

## Make one page that works in Preview and on the board

- Write one self-contained document: `<!doctype html>`, `<meta name="viewport" content="width=device-width,
  initial-scale=1">`, inline `<style>` and inline `<script>`. Preview loads no external scripts, stylesheets,
  fonts or images, so CDN links never load. A board in access-point mode has no internet either. Use inline SVG or
  `data:` images.
- Preview also blocks `fetch`, XHR, WebSocket, EventSource, form submission, iframes and workers. Draw the
  complete layout with placeholder values first. Then load live values with `fetch` from relative URLs such as
  `/api/state`, send actions with `fetch(..., {method: "POST"})`, and catch failures, so Preview shows the whole
  page and the board fills it in.
- Keep the page small (tens of KiB) and usable on a phone.

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Arduino C++ or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Arduino C++

### Arduino C++ page and server

Keep the page in a root header as one raw string literal. The board serves it and **Preview** lists it as
`INDEX_HTML`:

```cpp
// web_page.h
#pragma once
const char INDEX_HTML[] PROGMEM = R"rawliteral(<!doctype html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>Sensor</title>
<style>body{font-family:system-ui,sans-serif;margin:1rem}.value{font-size:2rem}</style></head>
<body><h1>Sensor</h1><p>Temperature <span id="temp" class="value">--</span> &deg;C</p>
<script>
fetch("/api/state").then(r => r.json()).then(s => { temp.textContent = s.temperature.toFixed(1); })
  .catch(() => { temp.title = "Live values appear when the board serves this page"; });
</script></body></html>)rawliteral";
```

- On ESP32, `#include <WiFi.h>` and `<WebServer.h>`, create `WebServer server(80);`, then
  `server.on("/", [] { server.send(200, "text/html", INDEX_HTML); });` and a JSON route such as `/api/state`.
  Call `server.begin()` in `setup()` and `server.handleClient()` in `loop()`, without long `delay()` calls.
  Keep a web server library the sketch already uses.
- Print the address: `Serial.print("http://"); Serial.println(WiFi.localIP());`.
- The closing `)rawliteral"` must not appear inside the page. Prefer `fetch` to ESPAsyncWebServer `%NAME%`
  templates: Preview shows placeholders as written, and a template needs every literal `%` doubled. Keep templates
  working if the sketch already uses them.

### MicroPython

### MicroPython page and server

Keep the page in a root `.py` module as one string assigned to a name. Upload sends it with `main.py`, and
**Preview** lists it as `INDEX_HTML`:

```python
# web_page.py
INDEX_HTML = '''<!doctype html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>Sensor</title></head>
<body><h1>Sensor</h1><p>Temperature <span id="temp">--</span> &deg;C</p>
<script>
fetch("/api/state").then(r => r.json()).then(s => { temp.textContent = s.temperature; }).catch(() => {});
</script></body></html>'''
```

- Serve it with `socket` (or a web framework already on the board), answer `/` with the page and `/api/state`
  with `json.dumps(...)`, and close each client socket.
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
