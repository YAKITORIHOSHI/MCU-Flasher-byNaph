"""Add link highlighting and hit-testing to the shipping serial text view in memory."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextLine
from PySide6.QtWidgets import QApplication

from main.core.log_colors import glass_inks
from main.qt.serial_panel import SerialOutputView

from .serial_links import find_links


def _utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


class _LinkHighlighter(QSyntaxHighlighter):
    def __init__(self, document, theme, found):
        super().__init__(document)
        self.ink = QColor(glass_inks(theme)["info"])
        self.found = found

    def highlightBlock(self, text):
        previous = offset = 0
        for link in find_links(text):
            if link.address.device_ip:
                self.found(link.address.url)
            offset += _utf16_length(text[previous:link.start])
            length = _utf16_length(text[link.start:link.end])
            style = QTextCharFormat()
            style.setAnchor(True)
            style.setAnchorHref(link.address.url)
            style.setFontUnderline(True)
            style.setForeground(self.ink)
            self.setFormat(offset, length, style)
            previous = link.end
            offset += length


def _link_at_offset(block, offset):
    for run in block.layout().formats():
        if run.start <= offset < run.start + run.length and run.format.isAnchor():
            return run.format.anchorHref()
    return ""


class LinkedSerialView(SerialOutputView):
    link_activated = Signal(str)
    device_seen = Signal(str)  # A board's LAN address was printed; View can open its page.

    def __init__(self, parent=None):
        super().__init__(parent)
        self._device = ""
        self._links = _LinkHighlighter(self.document(), self._theme_name, self._found_device)
        self._press = None
        self.viewport().setMouseTracking(True)
        self.setAccessibleName("Serial output with links")
        self.setAccessibleDescription("Click a link or place the cursor on it and press Enter.")

    def _found_device(self, url):
        if url != self._device:
            self._device = url
            self.device_seen.emit(url)

    def apply_theme(self, theme):
        super().apply_theme(theme)
        if hasattr(self, "_links"):
            self._links.ink = QColor(glass_inks(theme)["info"])
            self._links.rehighlight()

    def link_at(self, point):
        block = self.cursorForPosition(point).block()
        if not block.isValid():
            return ""
        layout = block.layout()
        offset = self.blockBoundingGeometry(block).translated(self.contentOffset()).topLeft()
        local = QPointF(point) - offset
        for index in range(layout.lineCount()):
            line = layout.lineAt(index)
            if line.naturalTextRect().contains(local):
                position = line.xToCursor(local.x(), QTextLine.CursorPosition.CursorOnCharacter)
                return _link_at_offset(block, position)
        return ""

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        link = self.link_at(point) if event.button() == Qt.MouseButton.LeftButton else ""
        self._press = (link, point) if link else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        link = self.link_at(event.position().toPoint())
        cursor = Qt.CursorShape.PointingHandCursor if link and not event.buttons() else Qt.CursorShape.IBeamCursor
        self.viewport().setCursor(cursor)
        if event.buttons() and self._press:
            if (event.position().toPoint() - self._press[1]).manhattanLength() >= QApplication.startDragDistance():
                self._press = None

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        press, self._press = self._press, None
        if press and event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            point = event.position().toPoint()
            if (point - press[1]).manhattanLength() < QApplication.startDragDistance() and self.link_at(point) == press[0]:
                self.link_activated.emit(press[0])

    def keyPressEvent(self, event):
        cursor = self.textCursor()
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not cursor.hasSelection()
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            link = _link_at_offset(cursor.block(), cursor.positionInBlock())
            if link:
                self.link_activated.emit(link)
                event.accept()
                return
        super().keyPressEvent(event)
