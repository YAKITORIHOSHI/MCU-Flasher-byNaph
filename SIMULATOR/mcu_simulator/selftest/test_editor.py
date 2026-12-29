"""The Sketch tab's editor: Monaco in the window, and the text field that takes over without it."""

import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
if hasattr(os, "geteuid") and os.geteuid() == 0:  # Chromium refuses its sandbox to root, e.g. in a container
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import theme
from gui.board_sketches import start_in
from gui.code_editor import CodeEditor, monaco_available
from gui.languages import ARDUINO, MICROPYTHON
from gui.main_window import MainWindow
from gui.projects import SaveProject, new_project
from gui.sketch_project import BoardSketch
from gui.uno_sketch import new_sketch

ENTER, BACK, CTRL = Qt.Key.Key_Return, Qt.Key.Key_Backspace, Qt.KeyboardModifier.ControlModifier


def until(predicate, seconds=20, what=""):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, f"Timed out waiting for {what}"
        QTest.qWait(15)


def typing(target, *keys, pace=0):
    for key in keys:
        for stroke in (key if isinstance(key, str) else (key,)):
            QTest.keyClick(target, stroke)
            QTest.qWait(pace)


def check_text_field() -> None:
    """Without Monaco the field still indents and closes brackets."""
    editor = CodeEditor()
    editor.setPlainText("")
    typing(editor, "void loop(", ")", " {", ENTER, "delay(5", ")", ";")
    assert editor.toPlainText() == "void loop() {\n    delay(5);\n}", editor.toPlainText()
    typing(editor, ENTER, "f(", BACK, BACK, 'print("a', '"')
    assert editor.toPlainText() == 'void loop() {\n    delay(5);\n    print("a")\n}', editor.toPlainText()
    editor.selectAll()
    typing(editor, "(")
    assert editor.toPlainText().startswith("(void loop()") and editor.toPlainText().endswith("})")
    editor.setPlainText("it")
    editor.moveCursor(editor.textCursor().MoveOperation.End)
    typing(editor, "'s")
    assert editor.toPlainText() == "it's", "An apostrophe after a letter stays single"
    for before, after in (("a😀b\nc", "a😀xb\nc"), ("abc", ""), ("", "z\n"), ("aaa", "aa"), ("x\ny", "x\n\ny")):
        editor.setPlainText(before)
        revision = editor.revision
        editor.take(after)
        assert editor.toPlainText() == after and editor.revision == revision, (before, after)
    print("The plain text field indents, closes and types over brackets")


def check_monaco(app) -> None:
    window = MainWindow()
    window.resize(1280, 800)
    window._replace_project(new_project(board_key="uno"))
    window.show()
    QTest.qWaitForWindowExposed(window)
    window.activateWindow()
    host = lambda: window._monaco

    def script(code):
        answer = []
        host().page.runJavaScript(f"JSON.stringify({code} ?? null)", answer.append)
        until(lambda: answer, 5, code)
        return json.loads(answer[0])

    def keys():
        """The widget that takes the page's keys."""
        return host().view.focusProxy()

    def write(*strokes):
        typing(keys(), *strokes, pace=25)

    def text():
        """The sketch as the rest of the app sees it, after the last key arrived."""
        window.sketch_panel.editor.sync()
        return window.sketch_panel.editor.toPlainText()

    try:
        until(lambda: window.sketch_panel.unstarted and window.sketch_panel.start_page.isVisible(), what="the question for the language")
        started = time.monotonic()
        window.sketch_panel.start_page.buttons[ARDUINO].click()
        editor = window.sketch_panel.editor
        until(lambda: editor.in_monaco, 30, "Monaco")
        print(f"Monaco took over after {time.monotonic() - started:.1f} s")
        assert host().view.isVisible() and not editor.viewport().isVisible()
        assert script("editorInstance.getValue()") == editor.toPlainText()
        assert script("editorInstance.getModel().getLanguageId()") == "arduino"
        assert script("[...document.fonts].some(font => font.family === 'Sketch Mono' && font.status === 'loaded')")
        assert "Sketch Mono" in script("editorInstance.getOption(monaco.editor.EditorOption.fontInfo).fontFamily")

        fitted = """(() => {
            const anchor = document.getElementById('monaco-anchor');
            const layout = editorInstance.getLayoutInfo();
            const row = document.querySelector('.view-overlays .current-line');
            return layout.width === anchor.clientWidth && layout.height === anchor.clientHeight &&
              row && Math.abs(row.getBoundingClientRect().right - anchor.getBoundingClientRect().right) <= 10;
        })()"""
        until(lambda: script(fitted), what="the current line across the first view")
        narrow = script("editorInstance.getLayoutInfo().width")
        window._open_page(window._serial_pages)
        window.resize(1536, 900)
        window._splitter.setSizes([560, 940])
        window._open_page(window._sketch_pages)
        until(lambda: editor.in_monaco and script("editorInstance.getLayoutInfo().width") > narrow and script(fitted),
              what="the current line across the resized view")
        # A formatted note, and the source again, follow the panel while they are on screen. No resize waits for a new page.
        files = window.sketch_panel.files
        assert files.add_project_file("NOTE.md")["success"]
        note = files.editor
        note.setPlainText("# Pins\n\n" + "One more line.\n\n" * 90)
        until(lambda: note.in_monaco, what="the note")
        pane = "(({clientWidth, scrollHeight, clientHeight}) => [innerWidth, clientWidth, scrollHeight > clientHeight])(document.getElementById('md-preview'))"
        for formatted in (True, False):
            files.preview_button.setChecked(formatted)
            for sizes in ([1000, 500], [560, 940]):
                before = note.width()
                window._splitter.setSizes(sizes)
                until(lambda: note.width() != before and script("innerWidth") == host().view.width() >= note.width() - 8,
                      what=f"a page as wide as its panel at {sizes}")
                if formatted:
                    page, inside, scrolls = script(pane)
                    assert scrolls and page - inside == 12, "The app's own thin scrollbar"
                else:
                    until(lambda: script(fitted), what="the current line across the panel")
        files.show_file(window.sketch_panel.files._name)
        editor = window.sketch_panel.editor
        until(lambda: editor.in_monaco, what="the sketch after the note")

        editor.setPlainText("")
        until(lambda: script("editorInstance.getValue()") == "", what="an empty sketch")
        editor.setFocus()
        until(lambda: script("editorInstance.hasTextFocus()"), what="the focus")
        write("void loop(", ")", " {", ENTER, "if (HIGH", ")", " {", ENTER, "x[1", "]", " = 2;")
        expected = "void loop() {\n    if (HIGH) {\n        x[1] = 2;\n    }\n}"
        assert text() == expected, text()
        write(ENTER, "f(", BACK)
        assert text() == expected.replace("2;\n", "2;\n        f\n"), "Backspace removes an empty pair"
        QTest.keyClick(keys(), Qt.Key.Key_Slash, CTRL)
        assert "        // f\n" in text(), text()
        while text() != "" and len(text()) < 200:
            before = text()
            QTest.keyClick(keys(), Qt.Key.Key_Z, CTRL)
            if text() == before:
                break
        assert text() == "", "Every step can be undone"

        # A key that works a button of the running circuit is only a letter for whoever writes code, until the map has the keyboard.
        button = window.engine.part(window._add_part("button", QPointF(0, 900)))
        window.trigger_keys.give(button.id, "pressed", "Q")
        for page in (window.view, editor):
            page.setFocus()
            QTest.qWait(50)
            with patch.object(MainWindow, "_circuit_on", True):
                QTest.keyPress(window.windowHandle(), Qt.Key.Key_Q)
                QTest.qWait(100)
                assert button.is_down == (page is window.view), page
                QTest.keyRelease(window.windowHandle(), Qt.Key.Key_Q)
                QTest.qWait(100)
                assert not button.is_down and text() == ("" if page is window.view else "q"), text()
        window._delete_part(button.id)

        # Words are colored in the simulator's own groups, and the common ones are suggested.
        editor.setPlainText("Servo s; // hi\nvoid setup() { if (HIGH) delay(5); }\n")
        until(lambda: script("editorInstance.getValue()").startswith("Servo"), what="the new text")
        tokens = [[token["type"] for token in line] for line in script("monaco.editor.tokenize(editorInstance.getValue(), 'arduino')")]
        assert any("sim.type" in token for token in tokens[0]) and any("comment" in token for token in tokens[0])
        assert {"sim.function", "sim.control", "sim.literal"} <= {
            ".".join(token.split(".")[:2]) for token in tokens[1]}, tokens
        script("(editorInstance.setPosition({lineNumber: 3, column: 1}), 1)")
        write("digitalWr")
        suggested = "[...document.querySelectorAll('.suggest-widget .monaco-list-row')].map(row => row.ariaLabel)"
        until(lambda: any("digitalWrite" in (row or "") for row in script(suggested)), 5, "suggestions")
        write(ENTER)
        assert "digitalWrite()" in text(), text()

        # The app reads the last keys even when it asks at once.
        write("7")
        with TemporaryDirectory() as folder:
            with patch.object(SaveProject, "ask", return_value=(folder, "Typed")):
                assert window._choose_save_project()
            path = Path(folder) / "Typed" / "sketches" / "Arduino-UNO-R3" / "Arduino-UNO-R3.ino"
            assert "digitalWrite(7)" in path.read_text(encoding="utf-8")
            write("8")
            QTest.keyClick(keys(), Qt.Key.Key_S, CTRL)
            until(lambda: "digitalWrite(78)" in path.read_text(encoding="utf-8"), 5, "Ctrl+S")

        # An AI's change to a part of the sketch leaves the cursor and the scroll position alone.
        long = "\n".join(f"int pin{line} = {line};" for line in range(200))
        editor.setPlainText(long)
        until(lambda: script("editorInstance.getValue()") == long, what="a long sketch")
        script("(editorInstance.setPosition({lineNumber: 100, column: 5}), editorInstance.setScrollTop(900), 1)")
        editor.setPlainText(long.replace("pin150 = 150", "pin150 = 15"))
        until(lambda: script("editorInstance.getValue()") == editor.toPlainText(), what="the small change")
        assert script("[editorInstance.getScrollTop(), editorInstance.getPosition().lineNumber]") == [900, 100]

        # Each board keeps its own text, cursor and undo steps in the one shared page.
        first, first_text = window._active_board, text()
        second = window._add_part("board:esp32-devkit-v4", QPointF(700, 300))
        start_in(window, second, ARDUINO)
        other = window.sketch_panel.editor
        until(lambda: other.in_monaco, what="the second board")
        assert not editor.in_monaco and host().view.parent() is other and other is not editor
        editor.appendPlainText("// from outside")
        until(lambda: script("editorInstance.getValue()") == other.toPlainText(), what="the second sketch")
        write("//2")
        assert text().startswith("//2") and "//2" not in editor.toPlainText()
        window._select_board(first)
        until(lambda: editor.in_monaco, what="the first board")
        until(lambda: script("editorInstance.getValue()") == first_text + "\n// from outside", what="the outside change")
        window._select_board(second)
        until(lambda: other.in_monaco, what="the second board again")
        QTest.keyClick(keys(), Qt.Key.Key_Z, CTRL)
        QTest.keyClick(keys(), Qt.Key.Key_Z, CTRL)
        assert not text().startswith("//2"), "The undo steps stay with the board"

        # MicroPython has its own indents, colors and names.
        window.set_board_sketch(second, BoardSketch(new_sketch(MICROPYTHON, "Python")))
        other = window.sketch_panel.editor
        until(lambda: other.in_monaco and script("editorInstance.getModel().getLanguageId()") == "python", what="the Python sketch")
        other.setPlainText("")
        until(lambda: script("editorInstance.getValue()") == "", what="an empty Python sketch")
        other.setFocus()
        until(lambda: script("editorInstance.hasTextFocus()"), what="the focus on the Python sketch")
        write("while Tr")
        until(lambda: any("True" in (row or "") for row in script(suggested)), 5, "Python suggestions")
        write(ENTER, ":", ENTER, "pin.val")
        until(lambda: any("value" in (row or "") for row in script(suggested)), 5, "the members")
        write(ENTER, "(1", ")")
        assert text() == "while True:\n    pin.value(1)", text()

        for mode in ("light", "default"):
            window._theme_toggle.set_mode(mode)
            QTest.qWait(50)
            ink = "getComputedStyle(document.querySelector('.view-line .mtk1') ?? document.body).color"
            assert script(ink), mode
        assert script("document.querySelector('.monaco-editor').className.includes('vs-dark')")
        # "it just suddenly lost the color of the code text/font? Like it was transparent": whatever takes the colors,
        # the page puts them back by itself.
        ink = "getComputedStyle(document.querySelector('.view-line .mtk1')).color"
        right = script(ink)
        script("(monaco.editor.setTheme('vs'), 1)")
        assert script(ink) != right
        until(lambda: script(ink) == right, 5, "the colors of the code")
        assert not script("sim.check()")

        window._open_page(window._serial_pages)
        window._delete_part(second)
        QTest.qWait(50)
        window._open_page(window._sketch_pages)
        until(lambda: editor.in_monaco, what="Monaco after its board was deleted")
        write("z")
        kept = text()
        assert "z" in kept

        # If the page dies, the text field carries on with everything that was typed.
        host().page.renderProcessTerminated.emit(host().page.RenderProcessTerminationStatus.CrashedTerminationStatus, 1)
        QTest.qWait(50)
        assert window._monaco is None and not editor.in_monaco and editor.viewport().isVisible()
        assert editor.toPlainText() == kept
        editor.setFocus()
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        typing(editor, "(")
        assert "()" in editor.toPlainText()
        print("Monaco types, indents, closes, suggests, saves, undoes and follows the boards")
    finally:
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            window.close()
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(50)


if __name__ == "__main__":
    settings = TemporaryDirectory()
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings.name)
    app = QApplication([])
    app.setStyle("Fusion")
    theme.apply_application_theme(app)
    check_text_field()
    if monaco_available():
        check_monaco(app)
    else:
        assert "--monaco" not in sys.argv, "Monaco or Qt WebEngine is missing here"
        print("Monaco was not checked: Qt WebEngine or MCU Flasher's editor files are missing")
    settings.cleanup()
