"""Optional ESP-IDF setup shared by the existing Bootstrap launch paths."""
from __future__ import annotations

import sys

from src.modules import micropython_tools


DESCRIPTION = f"Use ESP-IDF {micropython_tools.IDF_VERSION} to build MicroPython firmware."


def offer_pending(arguments, *, install_requested=False) -> bool:
    return ("--lite" not in arguments and "--new-window" not in arguments
            and (not micropython_tools.idf_ready() if install_requested else micropython_tools.bootstrap_offer_pending()))


def complete_offer(choice, *, report, cancelled=None):
    if choice not in ("install", "later"):
        return
    try:
        micropython_tools.remember_bootstrap_offer()
    except OSError as error:
        report(f"Could not record your ESP-IDF setup choice. {error}", "warn")
    if choice == "later":
        return

    report("Installing optional MicroPython firmware tools", "section")
    try:
        micropython_tools.install_idf(report=lambda line: report(line, "normal"), cancelled=cancelled)
    except (InterruptedError, KeyboardInterrupt):
        report("ESP-IDF setup cancelled. You can install it later in Settings.", "warn")
    except Exception as error:
        report(f"ESP-IDF setup failed. {error}\nYou can retry in Settings.", "warn")
    else:
        report("MicroPython firmware tools are ready.", "ok")


def offer_in_terminal(arguments):
    if sys.stdin is None or not sys.stdin.isatty() or not offer_pending(arguments):
        return
    print(f"{DESCRIPTION} You can also install it later in Settings.", flush=True)
    try:
        answer = input("Install ESP-IDF now? [y/N] ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return
    choice = "install" if answer in ("y", "yes") else "later"
    complete_offer(choice, report=lambda text, _tag: print(text, flush=True))
