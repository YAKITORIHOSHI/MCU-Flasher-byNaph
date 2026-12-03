# Web server: switch the LED from a browser
#
# Joins Wi-Fi, then serves a page with On and Off links at the address it prints.
# Fill in SSID and PASSWORD; your phone or computer must be on the same network.

import network
import socket
import time
from machine import Pin

SSID = "your-network"
PASSWORD = "your-password"

PAGE = """<!DOCTYPE html>
<html><head><meta name="viewport" content="width=device-width"><title>ESP32</title></head>
<body style="font-family: sans-serif">
<h1>The LED is {state}</h1>
<p><a href="/on">On</a> &nbsp; <a href="/off">Off</a></p>
</body></html>
"""

led = Pin(2, Pin.OUT)
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(SSID, PASSWORD)
for _ in range(40):
    if wlan.isconnected():
        break
    time.sleep_ms(500)
if not wlan.isconnected():
    raise RuntimeError("Wi-Fi did not connect: check SSID and PASSWORD")
print("Open http://%s/ in a browser" % wlan.ifconfig()[0])

server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(socket.getaddrinfo("0.0.0.0", 80)[0][-1])
server.listen(2)

while True:
    client, address = server.accept()
    try:
        request = client.recv(1024)  # b"GET /on HTTP/1.1 ..."
        parts = request.split(b" ")
        path = parts[1] if len(parts) > 1 else b"/"
        if path == b"/on":
            led.on()
        elif path == b"/off":
            led.off()
        client.send(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n")
        client.send(PAGE.format(state="on" if led.value() else "off").encode())
    except OSError as error:
        print("Request failed:", error)
    finally:
        client.close()
