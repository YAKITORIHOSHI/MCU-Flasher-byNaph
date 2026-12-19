package com.platformio.mcuflasher.sketches

import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.ATTRIBUTE_NAME
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.ANNOTATION
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.COMMENT
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.FUNCTION_NAME
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.IDENTIFIER_NAME
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.LITERAL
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
        for (name in listOf("Blink.ino", "src/cpp/Motor.cpp", "src/h/Pins.h", "src/hpp/Motor.hpp")) {
            assertEquals(name, SketchGrammar.SKETCH_CPP, CppHighlighting.grammarFor(name))
        }
        assertEquals(SketchGrammar.SKETCH_C, CppHighlighting.grammarFor("Blink.c"))
        assertEquals(SketchGrammar.SKETCH_C, CppHighlighting.grammarFor("src/c/util.c"))
        assertEquals(SketchGrammar.AVR_ASM, CppHighlighting.grammarFor("Blink.S"))
        assertEquals(SketchGrammar.AVR_ASM, CppHighlighting.grammarFor("src/S/delay.s"))
        assertEquals("python", CppHighlighting.grammarFor("main.py"))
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
        assertEquals(true, KEYWORD in styles("{\"on\": true}", "json"))
    }

    private fun colors(source: String, grammar: String): List<Pair<String, Int>> {
        val spans = CppHighlighting.spans(source, grammar).read()
        val lines = source.split('\n')
        return lines.indices.flatMap { index ->
            val line = spans.getSpansOnLine(index)
            line.mapIndexed { i, span ->
                val end = line.getOrNull(i + 1)?.column ?: lines[index].length
                lines[index].substring(span.column, end) to TextStyle.getForegroundColorId(span.style)
            }
        }.filter { it.first.isNotBlank() }
    }

    @Test fun assemblyIsColored() {
        val found = colors(
            "#include <avr/io.h>\n; blink\n.global main\nmain:\n    sbi _SFR_IO_ADDR(DDRB), PB5\nloop:\n    ldi r16, 0x20 ; mask\n    rjmp loop\n",
            SketchGrammar.AVR_ASM,
        )
        assertEquals(true, "#include" in found.filter { it.second == ANNOTATION }.joinToString { it.first })
        assertEquals(true, "; blink" to COMMENT in found)
        assertEquals(true, found.any { it.first.trim() == ".global" && it.second == ANNOTATION })
        assertEquals(true, "main:" to FUNCTION_NAME in found)
        assertEquals(true, "loop:" to FUNCTION_NAME in found)
        assertEquals(true, found.any { it.first.trim() == "sbi" && it.second == KEYWORD })
        assertEquals(true, found.any { it.first.trim() == "ldi" && it.second == KEYWORD })
        assertEquals(true, found.any { it.first.trim() == "rjmp" && it.second == KEYWORD })
        assertEquals(true, "_SFR_IO_ADDR" to FUNCTION_NAME in found)
        assertEquals(true, "DDRB" to IDENTIFIER_VAR in found)
        assertEquals(true, "PB5" to IDENTIFIER_VAR in found)
        assertEquals(true, "r16" to HTML_TAG in found)
        assertEquals(true, "0x20" to IDENTIFIER_VAR in found)
        assertEquals(true, "; mask" to COMMENT in found)
    }

    @Test fun cSketchesColorRegistersAndTypes() {
        val found = colors(
            "#include <avr/io.h>\nint main(void) {\n    uint8_t n = 0;\n    DDRB |= (1 << PB5);\n    _delay_ms(1000);\n}\n",
            SketchGrammar.SKETCH_C,
        )
        assertEquals(true, "int" to KEYWORD in found)
        assertEquals(true, "main" to FUNCTION_NAME in found)
        assertEquals(true, "uint8_t" to IDENTIFIER_NAME in found)
        assertEquals(true, "DDRB" to IDENTIFIER_VAR in found)
        assertEquals(true, "PB5" to IDENTIFIER_VAR in found)
        assertEquals(true, "_delay_ms" to FUNCTION_NAME in found)
        assertEquals(true, "1000" to IDENTIFIER_VAR in found)
        val ino = colors("void setup() {\n    pinMode(LED_BUILTIN, OUTPUT);\n    Serial.begin(115200);\n    String s = \"hi\";\n}\n", SketchGrammar.SKETCH_CPP)
        assertEquals(true, "LED_BUILTIN" to IDENTIFIER_VAR in ino)
        assertEquals(true, "Serial" to IDENTIFIER_NAME in ino)
        assertEquals(true, "String" to IDENTIFIER_NAME in ino)
        assertEquals(true, "\"hi\"" to LITERAL in ino)
    }

    @Test fun pythonIsColored() {
        val found = colors("import machine\n# blink\ndef tick(pin):\n    print(\"on\")\n", "python")
        assertEquals(true, "import" to KEYWORD in found)
        assertEquals(true, "# blink" to COMMENT in found)
        assertEquals(true, "tick" to FUNCTION_NAME in found)
        assertEquals(true, "\"on\"" to LITERAL in found)
    }
}
