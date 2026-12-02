"""Optional ESP-IDF setup shared by the existing Bootstrap launch paths."""
from __future__ import annotations

from src.modules import micropython_tools


DESCRIPTION = f"Install ESP-IDF {micropython_tools.IDF_VERSION} to use MicroPython sketches."


def offer_pending(arguments, *, install_requested=False) -> bool:
    return (install_requested and "--lite" not in arguments and "--new-window" not in arguments
            and not micropython_tools.idf_ready())


def complete_offer(choice, *, report, cancelled=None):
    if choice != "install":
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
