# Files: keep settings and a log on the board
#
# The board has a small file system; files stay after a reset or power loss.

import json
import os

SETTINGS = "settings.json"
DEFAULTS = {"brightness": 50, "name": "My ESP32", "starts": 0}


def load_settings():
    try:
        with open(SETTINGS) as file:
            return json.load(file)
    except (OSError, ValueError):  # Missing or damaged: start from the defaults
        return dict(DEFAULTS)


def save_settings(settings):
    with open(SETTINGS, "w") as file:
        json.dump(settings, file)


settings = load_settings()
settings["starts"] = settings.get("starts", 0) + 1
save_settings(settings)
print("Started", settings["starts"], "times with", settings)

with open("log.txt", "a") as log:  # "a" adds a line on every start
    log.write("start %d\n" % settings["starts"])

print("Files:", os.listdir())
print("log.txt has", os.stat("log.txt")[6], "bytes")
fs = os.statvfs("/")
print("Free space:", fs[0] * fs[3] // 1024, "KiB")
