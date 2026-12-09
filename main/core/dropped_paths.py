"""Files dropped on a terminal or the AI Assistant arrive as their paths, as in VS Code's terminal."""
from __future__ import annotations

import json
import shlex

# cmd and PowerShell read these as syntax outside quotes.
_WINDOWS_SPECIAL = set(" \t&()[]{}^=;!'+,`~%$@#")


def dropped_text(paths, *, windows: bool = False) -> str:
    """The paths quoted for the shell, then a space, so typing can go on after them."""
    quoted = [(f'"{path}"' if _WINDOWS_SPECIAL & set(path) else path) if windows else shlex.quote(path)
              for path in paths if path]
    return " ".join(quoted) + " " if quoted else ""


def accept_dropped_files(window) -> None:
    """Hand files dropped on a pywebview page to its ``window.mcuDropText``.

    WebView2 hides a dropped file's path from the page; pywebview's DOM events give it.
    """
    try:
        from webview.dom import DOMEventHandler
    except ImportError:  # An older pywebview: drops stay unhandled, as before.
        return

    def drop(event):
        files = (event.get("dataTransfer") or {}).get("files") or []
        text = dropped_text([item.get("pywebviewFullPath", "") for item in files], windows=True)
        if text:
            window.evaluate_js(f"window.mcuDropText?.({json.dumps(text)})")

    def allow(_event):
        """Preventing the default of these lets the page take the drop instead of opening the file."""

    try:
        document = window.dom.document
        document.events.dragenter += DOMEventHandler(allow, True, True)
        document.events.dragover += DOMEventHandler(allow, True, True, debounce=500)
        document.events.drop += DOMEventHandler(drop, True, True)
    except Exception as error:  # pylint: disable=broad-except
        print(f"[WARN] File drops are unavailable here: {error}")
