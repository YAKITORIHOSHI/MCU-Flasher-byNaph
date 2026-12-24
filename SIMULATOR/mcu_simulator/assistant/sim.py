"""sim COMMAND ...: ask the MCU Simulator window that has this project open to do something.

It leaves the words in inbox/ and prints what the window writes to outbox/. Files work in every assistant's sandbox and on
every system. ``sim help`` lists the commands."""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PICKED_UP, ANSWERED = 15, 140  # seconds; the window answers every command within about 100


def ask(words):
    name = f"{time.time_ns()}-{os.getpid()}.json"
    request, answer = HERE / "inbox" / name, HERE / "outbox" / name
    if not request.parent.is_dir():
        return False, "MCU Simulator has not opened this project's AI tab yet."
    scratch = request.with_suffix(".tmp")
    scratch.write_text(json.dumps(words), encoding="utf-8")
    scratch.replace(request)
    started = time.monotonic()
    while (waited := time.monotonic() - started) < ANSWERED:
        if answer.is_file():
            try:
                reply = json.loads(answer.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(.05)  # Windows can still hold a file that was just put in place
                continue
            answer.unlink(missing_ok=True)
            return bool(reply["ok"]), str(reply["text"])
        if waited > PICKED_UP and request.exists():
            request.unlink(missing_ok=True)
            return False, "MCU Simulator does not answer. This project must be open there, with its AI tab in use."
        time.sleep(.05)
    return False, "MCU Simulator took too long. `sim status` tells what it is doing."


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ok, text = ask(sys.argv[1:] or ["help"])
    print(text, file=sys.stdout if ok else sys.stderr)
    sys.exit(0 if ok else 1)
