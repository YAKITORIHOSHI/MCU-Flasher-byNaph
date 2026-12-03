# Wi-Fi: join a network and list the ones nearby
#
# Fill in your network's name and password. ESP32 boards use 2.4 GHz networks.

import network
import time

SSID = "your-network"
PASSWORD = "your-password"

wlan = network.WLAN(network.STA_IF)
wlan.active(True)

if not wlan.isconnected():
    print("Connecting to", SSID)
    wlan.connect(SSID, PASSWORD)
    for _ in range(40):  # Up to 20 s
        if wlan.isconnected():
            break
        time.sleep_ms(500)

if wlan.isconnected():
    print("Connected. IP address:", wlan.ifconfig()[0], " signal:", wlan.status("rssi"), "dBm")
else:
    print("Not connected (status %d)." % wlan.status())
    print("Check SSID and PASSWORD, and that the network is 2.4 GHz.")

print("Nearby networks:")
for ssid, bssid, channel, rssi, security, hidden in wlan.scan():
    print("  %-32s channel %2d  %d dBm" % (ssid.decode(), channel, rssi))
