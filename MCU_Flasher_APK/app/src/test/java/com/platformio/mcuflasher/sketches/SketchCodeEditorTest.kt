package com.platformio.mcuflasher.sketches

import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_COMMENT
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_CONTROL
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_DIRECTIVE
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_FUNCTION
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_LITERAL
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_TEXT
import com.platformio.mcuflasher.sketches.SyntaxInk.ARDUINO_TYPE
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_BRACKET
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_COMMENT
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_CONTROL
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_FUNCTION
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_KEYWORD
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_NUMBER
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_SELECTOR
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_STRING
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_TAG
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_TYPE
import com.platformio.mcuflasher.sketches.SyntaxInk.CODE_VARIABLE
import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme.TEXT_NORMAL
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchCodeEditorTest {
    @Test fun enterIndentsAfterAnOpeningBrace() {
        assertEquals(4, indentAdvance("void loop() {"))
        assertEquals(4, indentAdvance("    if (on) { // wait"))
        assertEquals(0, indentAdvance("    delay(1);"))
        assertEquals(0, indentAdvance("    x = '{'; // {"))
    }

    @Test fun enterIndentsAfterAPythonBlockOrAnOpenBracket() {
        for (line in listOf("while True:", "    if on:  # wait", "pins = [", "print(", "x = {")) assertEquals(line, 4, indentAdvance(line, python = true))
        for (line in listOf("    x = 1", "# TODO:", "", "x = {}")) assertEquals(line, 0, indentAdvance(line, python = true))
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
                0 to ARDUINO_TYPE, 3 to ARDUINO_TEXT, 8 to ARDUINO_LITERAL, 9 to ARDUINO_TEXT, 11 to ARDUINO_COMMENT,
                16 to ARDUINO_TEXT,
            ),
            line(0),
        )
        assertEquals(listOf(0 to ARDUINO_COMMENT), line(1))
        assertEquals(listOf(0 to ARDUINO_COMMENT, 4 to ARDUINO_TEXT, 5 to ARDUINO_TYPE), line(2))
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

    private fun List<Pair<String, Int>>.has(text: String, color: Int) =
        assertTrue("$text should be $color in $this", any { it.first.trim() == text && it.second == color })

    @Test fun arduinoSketchesTakeArduinoIdeColors() {
        val ino = colors(
            "#include <Wire.h>\n#define LED_PIN 13\nvoid setup() {\n    pinMode(LED_BUILTIN, OUTPUT);\n" +
                "    Serial.begin(115200);\n    String s = \"hi\";\n    if (digitalRead(2) == HIGH) return;\n    bool on = true;\n}\n",
            SketchGrammar.SKETCH_CPP,
        )
        ino.has("void", ARDUINO_TYPE)
        ino.has("bool", ARDUINO_TYPE)
        ino.has("setup", ARDUINO_FUNCTION)
        ino.has("pinMode", ARDUINO_FUNCTION)
        ino.has("digitalRead", ARDUINO_FUNCTION)
        ino.has("LED_BUILTIN", ARDUINO_LITERAL)
        ino.has("HIGH", ARDUINO_LITERAL)
        ino.has("Serial", ARDUINO_TYPE)
        ino.has("String", ARDUINO_TYPE)
        ino.has("\"hi\"", ARDUINO_LITERAL)
        ino.has("115200", ARDUINO_LITERAL)
        ino.has("if", ARDUINO_CONTROL)
        ino.has("return", ARDUINO_CONTROL)
        ino.has("true", ARDUINO_LITERAL)
        ino.has("<Wire.h>", ARDUINO_LITERAL)
        assertTrue(ino.toString(), ino.any { it.first.contains("include") && it.second == ARDUINO_DIRECTIVE })
        assertTrue(ino.toString(), ino.any { it.first.contains("define") && it.second == ARDUINO_DIRECTIVE })
        ino.has("LED_PIN", ARDUINO_LITERAL)
        ino.has("13", ARDUINO_LITERAL)
    }

    @Test fun cSketchesColorRegistersAndTypes() {
        val found = colors(
            "#include <avr/io.h>\nint main(void) {\n    uint8_t n = 0;\n    DDRB |= (1 << PB5);\n    _delay_ms(1000);\n" +
                "    while (1) {\n    }\n}\n",
            SketchGrammar.SKETCH_C,
        )
        found.has("int", ARDUINO_TYPE)
        found.has("main", ARDUINO_FUNCTION)
        found.has("uint8_t", ARDUINO_TYPE)
        found.has("DDRB", ARDUINO_LITERAL)
        found.has("PB5", ARDUINO_LITERAL)
        found.has("_delay_ms", ARDUINO_FUNCTION)
        found.has("1000", ARDUINO_LITERAL)
        found.has("while", ARDUINO_CONTROL)
    }

    @Test fun assemblyIsColored() {
        val found = colors(
            "#include <avr/io.h>\n; blink\n.global main\nmain:\n    sbi _SFR_IO_ADDR(DDRB), PB5\nloop:\n    ldi r16, 0x20 ; mask\n    rjmp loop\n",
            SketchGrammar.AVR_ASM,
        )
        assertTrue("#include" in found.filter { it.second == ARDUINO_DIRECTIVE }.joinToString { it.first })
        found.has("; blink", ARDUINO_COMMENT)
        found.has(".global", ARDUINO_DIRECTIVE)
        found.has("main:", ARDUINO_FUNCTION)
        found.has("loop:", ARDUINO_FUNCTION)
        found.has("sbi", ARDUINO_TYPE)
        found.has("ldi", ARDUINO_TYPE)
        found.has("rjmp", ARDUINO_CONTROL)
        found.has("_SFR_IO_ADDR", ARDUINO_FUNCTION)
        found.has("DDRB", ARDUINO_LITERAL)
        found.has("PB5", ARDUINO_LITERAL)
        found.has("r16", ARDUINO_LITERAL)
        found.has("0x20", ARDUINO_LITERAL)
        found.has("; mask", ARDUINO_COMMENT)
    }

    @Test fun htmlTakesVsCodeColors() {
        val found = colors(
            "<!-- page -->\n<div class=\"card\">Hi</div>\n<style>\nh1 { color: #fff; margin: 4px; }\n</style>\n",
            "markup",
        )
        found.has("<!-- page -->", CODE_COMMENT)
        found.has("div", CODE_TAG)
        found.has("<", CODE_BRACKET)
        found.has("class", CODE_VARIABLE)
        assertTrue(found.toString(), found.any { it.first.contains("card") && it.second == CODE_STRING })
        found.has("h1", CODE_SELECTOR)
        found.has("color", CODE_VARIABLE)
        found.has("#fff", CODE_NUMBER)
        found.has("4px", CODE_NUMBER)
    }

    @Test fun cssAndScriptTakeVsCodeColors() {
        val css = colors("body {\n  color: red;\n  width: 50%;\n}\n", "css")
        css.has("body", CODE_SELECTOR)
        css.has("color", CODE_VARIABLE)
        css.has("red", CODE_STRING)
        css.has("50%", CODE_NUMBER)
        val js = colors(
            "// tick\nconst count = 1;\nfunction tick(on) {\n  if (on) return fetch(\"/led\");\n  return new Date();\n}\n",
            "javascript",
        )
        js.has("// tick", CODE_COMMENT)
        js.has("const", CODE_KEYWORD)
        js.has("function", CODE_KEYWORD)
        js.has("if", CODE_CONTROL)
        js.has("return", CODE_CONTROL)
        js.has("tick", CODE_FUNCTION)
        js.has("fetch", CODE_FUNCTION)
        js.has("\"/led\"", CODE_STRING)
        js.has("1", CODE_NUMBER)
        js.has("Date", CODE_TYPE)
        assertTrue(js.toString(), js.any { it.first.contains("count") && it.second == CODE_VARIABLE })
        val json = colors("{\"on\": true, \"n\": 2}", "json")
        json.has("true", CODE_KEYWORD)
        json.has("2", CODE_NUMBER)
    }

    @Test fun plainTextStaysPlain() {
        assertEquals(setOf(TEXT_NORMAL), colors("plain words", "none").map { it.second }.toSet())
    }

    @Test fun pythonIsColored() {
        val found = colors("import machine\n# blink\ndef tick(pin):\n    print(\"on\")\n", "python")
        found.has("import", CODE_CONTROL)
        found.has("# blink", CODE_COMMENT)
        found.has("def", CODE_KEYWORD)
        found.has("tick", CODE_FUNCTION)
        found.has("\"on\"", CODE_STRING)
    }

    @Test fun everyInkHasAColor() {
        val ids = SyntaxInk.colors.map { it.first }
        assertEquals(ids.size, ids.toSet().size)
        assertTrue(ids.all { it > 255 })
    }
}
