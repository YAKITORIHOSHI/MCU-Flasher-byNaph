"""Files dragged onto an embedded terminal page are typed in as their paths."""
from __future__ import annotations

import json

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

from main.core.dropped_paths import dropped_text


def local_paths(mime) -> list[str]:
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile()] if mime is not None and mime.hasUrls() else []


class PathDrop(QObject):
    """Take local files dropped on a web view, which would otherwise open them, and paste their paths.

    Qt delivers drags to the view's render widget, created later: children are watched as they appear.
    """

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        for widget in (view, view.focusProxy()):
            self._watch(widget)

    def _watch(self, widget):
        if isinstance(widget, QWidget):
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.ChildAdded:
            self._watch(event.child())
        elif kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            paths = local_paths(event.mimeData())
            if paths:
                event.acceptProposedAction()
                if kind == QEvent.Type.Drop:
                    self._view.page().runJavaScript(f"window.mcuDropText?.({json.dumps(dropped_text(paths))})")
                return True
        return False
