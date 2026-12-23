# Skill: MicroPython sketches

- A MicroPython sketch runs on ESP32 and ESP8266 boards. `main.py` in its root starts after every restart; an
  optional `boot.py` runs before it. Other root `.py` files are modules: `sensors.py` is `import sensors`. There
  are no `src/` folders and no other main file.
- Use MicroPython's own modules (`machine`, `network`, `time`, `socket`, `neopixel`, `dht`, `asyncio`) and choose
  pins for the selected board. Arduino libraries, `setup()`/`loop()` and Flavour do not apply. For a driver the
  firmware lacks, add its source as a root `.py` file.
- Files in `data/`, such as a web page, are on the board under `/data`: `open("/data/index.html")`.
- Passwords, API keys and tokens stay in **Secret Keys**: `from secret_keys import WIFI_PASSWORD`. Upload sends
  that module with the keys the sketch names. Never create `secret_keys.py`; ask the user to add a missing key.
- **Compile** checks every `.py` file's syntax. **Upload** goes over USB: a board without MicroPython gets its
  firmware first, then the files, and restarts.
- The **Serial monitor** runs at 115200 baud and shows `print()` and tracebacks. **Send** types a line into the
  running program (`sys.stdin`) or MicroPython's `>>>` prompt, and **Ctrl+C** stops the program.
- Keep a sketch interruptible, because Upload stops it with Ctrl+C: never call `micropython.kbd_intr(-1)`, never
  catch `KeyboardInterrupt` (a bare `except:` does), sleep in steps of 100 ms or less, and give blocking sockets
  a timeout.
- In a wiring comment, use `#`: `led = Pin(2, Pin.OUT)  # <start-%LED%OUTPUT%RESISTOR#220%-end>`.
