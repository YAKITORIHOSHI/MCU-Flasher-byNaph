"""The sketch editor: MCU Flasher's Monaco over a plain Qt text field.

The text field always holds the sketch, so the rest of the app reads and writes it like any other field.
Monaco shows on top when Qt WebEngine can run it. Without WebEngine, or if its process dies, the field is
the editor, with the same automatic indents and closing brackets.
"""

from __future__ import annotations

import json
import os
from functools import partial
from itertools import count
from pathlib import Path
from weakref import WeakValueDictionary

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QFontInfo, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QTextBrowser
from shiboken6 import isValid

from gui import look, theme
from gui.arduino_syntax import INKS, WORDS, ArduinoSyntax

try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # e.g. a Windows runtime from before the simulator needed it
    QWebEngineView = None

MONACO = Path(__file__).resolve().parents[3] / "src" / "editor"
LANGUAGES = {".md": "markdown", ".html": "html", ".htm": "html", ".css": "css", ".js": "javascript",
             ".json": "json", ".txt": "plaintext", ".py": "python"}
PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
_ids = count(1)


def monaco_available() -> bool:
    """``MCU_SIM_EDITOR=plain`` keeps the text field, for tests and for computers short on memory."""
    return (QWebEngineView is not None and os.environ.get("MCU_SIM_EDITOR") != "plain"
            and (MONACO / "bundle.js").is_file())


class _Bridge(QObject):
    """What the page can call."""

    typed = Signal(str, int, str)
    ready = Signal()
    quiet = Signal()

    @Slot(result=str)
    def hello(self) -> str:
        groups = {"control": [], "type": [], "literal": []}
        for word, group in WORDS.items():
            groups[group].append(word)
        return json.dumps(groups)

    @Slot()
    def started(self) -> None:
        self.ready.emit()

    @Slot()
    def settled(self) -> None:
        self.quiet.emit()

    @Slot(str)
    def open_link(self, address: str) -> None:
        """A link in a formatted note. Only web and mail addresses leave the page."""
        url = QUrl(address)
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)

    @Slot(str, int, str)
    def edited(self, sketch: str, revision: int, text: str) -> None:
        self.typed.emit(sketch, revision, text)


class MonacoHost(QObject):
    """One Monaco for a whole window. It moves to whichever sketch is showing, so eight boards cost one page."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.ready = False
        self.editor = None  # the CodeEditor it is showing
        self.sketches = WeakValueDictionary()  # every CodeEditor it has shown, by its id
        self.profile = QWebEngineProfile(self)  # keeps nothing on disk
        self.view = QWebEngineView(window)
        self.view.hide()
        self.view.setAcceptDrops(False)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.page = QWebEnginePage(self.profile, self.view)
        self.page.setBackgroundColor(Qt.GlobalColor.transparent)  # the panel and the field's own frame show through
        settings = self.page.settings()
        for name, on in (("LocalContentCanAccessFileUrls", True), ("LocalContentCanAccessRemoteUrls", False),
                         ("JavascriptCanAccessClipboard", True), ("JavascriptCanPaste", True),
                         ("JavascriptCanOpenWindows", False), ("ScrollAnimatorEnabled", False)):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, name), on)
        self.bridge = _Bridge(self)
        self.bridge.typed.connect(self._typed)
        self.bridge.ready.connect(self._started)
        self.channel = QWebChannel(self.page)
        self.channel.registerObject("bridge", self.bridge)
        self.page.setWebChannel(self.channel)
        self.page.renderProcessTerminated.connect(lambda *_: self.retire())
        for name in ("Back", "Forward", "Reload", "SavePage", "ViewSource"):  # the find box has a browser's menu
            self.page.action(getattr(QWebEnginePage.WebAction, name)).setVisible(False)
        self.view.setPage(self.page)
        page = Path(__file__).with_name("code_editor.html").read_text(encoding="utf-8")
        self.page.setHtml(page, QUrl.fromLocalFile(str(MONACO) + "/"))

    def run(self, call: str, *arguments, then=None) -> None:
        script = f"sim.{call}({', '.join(map(json.dumps, arguments))})"
        self.page.runJavaScript(script, *(() if then is None else (then,)))

    def _started(self) -> None:
        self.ready = True
        self.look()
        if self.editor is not None:
            self.show(self.editor)

    def show(self, editor) -> None:
        """Bring Monaco to this sketch. The text field stays in view until the page has it."""
        self.editor = editor
        if not self.ready:
            return
        if editor.sketch_id not in self.sketches:
            self.sketches[editor.sketch_id] = editor
            editor.destroyed.connect(partial(self._drop, editor.sketch_id))
        if self.view.parent() is not editor:
            self.view.setParent(editor)
        self.fit()
        self.run("open", editor.sketch_id, editor.revision, editor.toPlainText(),
                 editor.textCursor().position(), editor.language, editor.preview, then=lambda _: self._opened(editor))

    def _opened(self, editor) -> None:
        if self.editor is editor and isValid(editor) and editor.isVisible() and not editor.in_monaco:
            focused = editor.hasFocus()
            editor.set_monaco(self.view)
            self.view.show()
            self.fit()
            if focused:
                self.view.setFocus()

    def _drop(self, sketch: str, *_) -> None:
        if isValid(self) and self.ready:
            self.run("drop", sketch)

    def leave(self, editor) -> None:
        """Move out of a sketch that is closing or hidden, so Monaco never goes down with it."""
        if self.editor is editor:
            self.editor = None
            editor.set_monaco(None)
            self.view.hide()
            self.view.setParent(self.window)

    def fit(self) -> None:
        self.view.setGeometry(self.editor.contentsRect().adjusted(2, 2, -2, -2))
        if self.view.isVisible():
            self.run("layout")

    def look(self) -> None:
        if not self.ready:
            return
        light = theme.glass_is_light()
        inks, face = INKS[light], QFontInfo(theme.mono_font(10))
        plain, accent = inks["text"], theme.Theme.CYAN
        sheet, bar = theme.Theme.BG_DARKEST, look._color(look.tokens()["handle"])
        handle = f"{bar.name()}{bar.alpha():02x}"
        self.run("look", {
            "dark": not light, "inks": inks, "size": max(12, face.pixelSize()),
            "colors": {
                "editor.background": "#00000000", "editorGutter.background": "#00000000", "editor.foreground": plain,
                **{f"editorBracketHighlight.foreground{level}": plain for level in range(1, 7)},
                "focusBorder": "#00000000", "editorCursor.foreground": accent,
                "editorLineNumber.foreground": plain + "80", "editorLineNumber.activeForeground": plain,
                "editor.lineHighlightBackground": plain + "14", "editor.lineHighlightBorder": "#00000000",
                "editor.selectionBackground": accent + "55", "editor.inactiveSelectionBackground": accent + "33",
                "editorBracketMatch.background": accent + "33", "editorBracketMatch.border": accent,
                "editorIndentGuide.background1": plain + "22", "editorIndentGuide.activeBackground1": plain + "55",
                "editorWidget.background": sheet, "editorWidget.foreground": plain, "editorWidget.border": plain + "44",
                "editorSuggestWidget.selectedBackground": accent + "33", "editorSuggestWidget.selectedForeground": plain,
                "editorSuggestWidget.selectedIconForeground": plain,
                "editorSuggestWidget.highlightForeground": accent,
                "editorSuggestWidget.focusHighlightForeground": accent, "input.background": plain + "18",
                "input.foreground": plain, "menu.background": sheet, "menu.foreground": plain,
                "quickInput.background": sheet, "quickInput.foreground": plain,
                "textLink.foreground": accent, "scrollbar.shadow": "#00000000", "scrollbarSlider.background": handle,
                "scrollbarSlider.hoverBackground": accent, "scrollbarSlider.activeBackground": accent}})

    def _typed(self, sketch: str, revision: int, text: str) -> None:
        editor = self.sketches.get(sketch)
        if editor is not None and isValid(editor) and revision == editor.revision:
            editor.take(text)

    def settle(self) -> None:
        """Wait for the last keystrokes. They normally arrive by themselves a moment after typing."""
        if self.editor is None or not self.editor.in_monaco:
            return
        loop, limit = QEventLoop(), QTimer()
        limit.setSingleShot(True)
        limit.timeout.connect(loop.quit)
        self.bridge.quiet.connect(loop.quit)
        self.run("settle")
        limit.start(500)
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def retire(self) -> None:
        """Go back to the text field for good. It has everything up to the last keystroke."""
        if self.window is None:
            return
        self.window._monaco = None
        self.window._monaco_retired = True
        self.window = None
        self.ready = False
        editor, self.editor = self.editor, None
        if editor is not None and isValid(editor):
            editor.set_monaco(None)
        # The page has to go before its profile.
        self.view.hide()
        self.view.setParent(None)
        self.page.deleteLater()
        self.view.deleteLater()
        self.page.destroyed.connect(self.deleteLater)


class CodeEditor(QPlainTextEdit):
    def __init__(self, parent=None, *, name="Sketch.ino"):
        super().__init__(parent)
        self.setFont(theme.mono_font(10))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.language = LANGUAGES.get(Path(name).suffix.lower(), "arduino")
        self.preview = False     # a Markdown note shown formatted
        self._page = None
        self.syntax = (ArduinoSyntax(self.document(), light=theme.glass_is_light())
                       if self.language == "arduino" else None)
        self.sketch_id = f"sketch-{next(_ids)}"
        self.revision = 1        # goes up when the app, not the person in Monaco, changes the text
        self.in_monaco = False
        self._taking = False
        self.document().contentsChange.connect(self._changed)

    # ── Monaco ───────────────────────────────────────────────────────────────
    def _host(self, *, create=False):
        window = self.window()
        host = getattr(window, "_monaco", None)
        if host is None and create and monaco_available() and not getattr(window, "_monaco_retired", False):
            host = window._monaco = MonacoHost(window)
        return host

    def set_monaco(self, view) -> None:
        self.in_monaco = view is not None
        self.viewport().setVisible(view is None)
        policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if view is None else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self.setHorizontalScrollBarPolicy(policy)
        self.setVerticalScrollBarPolicy(policy)
        self.setFocusProxy(view)
        self._show_page()

    def set_preview(self, on: bool) -> None:
        """Show a Markdown note formatted, or its source again."""
        self.preview = on
        self._show_page()
        self._refresh_monaco()

    def _show_page(self) -> None:
        """The formatted note without Monaco, which draws its own."""
        wanted = self.preview and not self.in_monaco
        if wanted and self._page is None:
            self._page = QTextBrowser(self)
            self._page.setOpenExternalLinks(True)
            self._page.setAccessibleName("Formatted Markdown")
        if self._page is not None:
            if wanted:
                ground = theme.map_color().name()  # solid, or the source would show through it
                self._page.setStyleSheet(f"QTextBrowser {{ background: {ground}; border-radius: 10px; padding: 8px; }}")
                self._page.setMarkdown(self.toPlainText())
                self._page.setGeometry(self.rect())
                self._page.raise_()
            self._page.setVisible(wanted)

    def take(self, text: str) -> None:
        """Copy what was typed in Monaco, touching only the part that changed."""
        old = self.toPlainText()
        if text == old:
            return
        start = len(os.path.commonprefix((old, text)))
        end = len(os.path.commonprefix((old[start:][::-1], text[start:][::-1])))
        gone, new = old[start:len(old) - end], text[start:len(text) - end]
        units = lambda part: len(part.encode("utf-16-le", "surrogatepass")) // 2  # how Qt counts positions
        cursor = QTextCursor(self.document())
        cursor.setPosition(units(old[:start]))
        cursor.setPosition(cursor.position() + units(gone), QTextCursor.MoveMode.KeepAnchor)
        self._taking = True
        try:
            cursor.insertText(new)
        finally:
            self._taking = False

    def _changed(self, _position, removed, added) -> None:
        if not self._taking and (removed or added):
            self.revision += 1
            host = self._host()
            if host is not None and host.editor is self:
                QTimer.singleShot(0, self, self._refresh_monaco)

    def _refresh_monaco(self) -> None:
        host = self._host()
        if host is not None and host.editor is self:
            host.show(self)

    def sync(self) -> None:
        """Make sure the text has every keystroke, before it is saved or compiled."""
        host = self._host()
        if host is not None and host.editor is self:
            host.settle()

    def refresh_theme(self) -> None:
        if self.syntax is not None:
            self.syntax.set_theme(light=theme.glass_is_light())
        if (host := self._host()) is not None and host.editor in (self, None):
            host.look()

    def showEvent(self, event):
        super().showEvent(event)
        if self.in_monaco:
            self._host().fit()
        elif not event.spontaneous() and self.isEnabled() and (host := self._host(create=True)) is not None:
            host.show(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous() and (host := self._host()) is not None:
            host.leave(self)

    def event(self, event):
        """Follow every resize. resizeEvent() is the viewport's own, and Monaco hides the viewport."""
        done = super().event(event)
        if event.type() == QEvent.Type.Resize and isValid(self):
            if (host := self._host()) is not None and host.ready and host.editor is self:
                host.fit()
            self._show_page()
        return done

    # ── the text field on its own ────────────────────────────────────────────
    def keyPressEvent(self, event):
        cursor, typed = self.textCursor(), event.text()
        line = cursor.block().text()
        column = cursor.positionInBlock()
        after = line[column:column + 1]
        chosen = cursor.selectedText()
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            before = line[:column] if not chosen else line[:cursor.selectionStart() - cursor.block().position()]
            indent = before[:len(before) - len(before.lstrip())]
            opened = before.rstrip().endswith(":" if self.language == "python" else "{")
            cursor.beginEditBlock()
            cursor.insertText("\n" + indent + "    " * opened)
            if opened and after == "}" and not chosen:
                cursor.insertText("\n" + indent)
                cursor.movePosition(QTextCursor.MoveOperation.Up)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            cursor.endEditBlock()
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
        elif typed and not chosen and typed == after and typed in PAIRS.values():
            cursor.movePosition(QTextCursor.MoveOperation.Right)  # type over the bracket that is already there
            self.setTextCursor(cursor)
        elif typed in PAIRS and (chosen or not (after.isalnum() or after == "_")) and not (
                typed in "\"'" and not chosen and line[column - 1:column].isalnum()):
            cursor.insertText(typed + chosen.replace("\u2029", "\n") + PAIRS[typed])
            cursor.movePosition(QTextCursor.MoveOperation.Left)
            self.setTextCursor(cursor)
        elif (event.key() == Qt.Key.Key_Backspace and not event.modifiers() and not chosen and column
              and after and PAIRS.get(line[column - 1]) == after):
            cursor.movePosition(QTextCursor.MoveOperation.Left)
            cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, 2)
            cursor.removeSelectedText()
        else:
            super().keyPressEvent(event)
