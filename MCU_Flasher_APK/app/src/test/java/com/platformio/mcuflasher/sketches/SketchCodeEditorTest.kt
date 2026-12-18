package com.platformio.mcuflasher.sketches

import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.ATTRIBUTE_NAME
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.COMMENT
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.HTML_TAG
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.IDENTIFIER_VAR
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.KEYWORD
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.OPERATOR
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.TEXT_NORMAL
import org.junit.Assert.assertEquals
import org.junit.Test

class SketchCodeEditorTest {
    @Test fun enterIndentsAfterAnOpeningBrace() {
        assertEquals(4, indentAdvance("void loop() {"))
        assertEquals(4, indentAdvance("    if (on) { // wait"))
        assertEquals(0, indentAdvance("    delay(1);"))
        assertEquals(0, indentAdvance("    x = '{'; // {"))
    }

    @Test fun closingBraceOnABlankLineMovesBackOneLevel() {
        assertEquals(4, closingBraceCut("        "))
        assertEquals(2, closingBraceCut("  "))
        assertEquals(1, closingBraceCut("\t\t"))
        assertEquals(0, closingBraceCut("    x = '"))
        assertEquals(0, closingBraceCut(""))
    }

    @Test fun highlightingMapsTokensToLinesAndColumns() {
        val spans = CppHighlighting.spans("int x = 1; // hi\n/* a\nb */ void")
        fun line(index: Int) = spans.read().getSpansOnLine(index).map { it.column to TextStyle.getForegroundColorId(it.style) }
        assertEquals(
            listOf(
                0 to KEYWORD, 3 to TEXT_NORMAL, 6 to OPERATOR, 7 to TEXT_NORMAL, 8 to IDENTIFIER_VAR, 9 to TEXT_NORMAL,
                11 to COMMENT, 16 to TEXT_NORMAL,
            ),
            line(0),
        )
        assertEquals(listOf(0 to COMMENT), line(1))
        assertEquals(listOf(0 to COMMENT, 4 to TEXT_NORMAL, 5 to KEYWORD), line(2))
    }

    @Test fun eachSketchFileTypeHasItsGrammar() {
        for (name in listOf("Blink.ino", "main.c", "src/cpp/Motor.cpp", "src/h/Pins.h", "src/hpp/Motor.hpp", "src/S/delay.S")) {
            assertEquals(name, "cpp", CppHighlighting.grammarFor(name))
        }
        assertEquals("markup", CppHighlighting.grammarFor("data/index.html"))
        assertEquals("css", CppHighlighting.grammarFor("data/style.css"))
        assertEquals("javascript", CppHighlighting.grammarFor("data/app.js"))
        assertEquals("markdown", CppHighlighting.grammarFor("README.md"))
        assertEquals(null, CppHighlighting.grammarFor("notes.txt"))
    }

    @Test fun webFilesAreColored() {
        fun styles(source: String, grammar: String) =
            CppHighlighting.spans(source, grammar).read().getSpansOnLine(0).map { TextStyle.getForegroundColorId(it.style) }.toSet()
        assertEquals(true, HTML_TAG in styles("<div class=\"a\">hi</div>", "markup"))
        assertEquals(true, ATTRIBUTE_NAME in styles("body { color: red; }", "css"))
        assertEquals(true, KEYWORD in styles("const x = 1;", "javascript"))
        assertEquals(setOf(TEXT_NORMAL), styles("plain words", "none"))
    }
}
