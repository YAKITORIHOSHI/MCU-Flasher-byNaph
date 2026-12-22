package com.platformio.mcuflasher.sketches

import androidx.compose.ui.graphics.Color
import io.github.rosemoe.sora.lang.styling.MappedSpans
import io.github.rosemoe.sora.lang.styling.Spans
import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme
import io.noties.prism4j.Prism4j
import java.util.Locale

/**
 * The editor's syntax colors, as color slots past Sora's own. MCU files (.ino, .c, .cpp, .h, .hpp, .S) take Arduino IDE
 * 2's Dark theme, the desktop editor's Arduino palette; the Web Bundle, JSON, Python and Markdown take VS Code's Dark+.
 */
internal object SyntaxInk {
    // Arduino IDE (Dark): the desktop editor's arduinoDark palette, on the same #101B2A page.
    const val ARDUINO_TEXT = 300
    const val ARDUINO_COMMENT = 301
    const val ARDUINO_TYPE = 302
    const val ARDUINO_FUNCTION = 303
    const val ARDUINO_LITERAL = 304
    const val ARDUINO_CONTROL = 305
    const val ARDUINO_DIRECTIVE = 306

    // VS Code Dark+.
    const val CODE_TEXT = 320
    const val CODE_COMMENT = 321
    const val CODE_KEYWORD = 322
    const val CODE_CONTROL = 323
    const val CODE_FUNCTION = 324
    const val CODE_TYPE = 325
    const val CODE_VARIABLE = 326
    const val CODE_STRING = 327
    const val CODE_NUMBER = 328
    const val CODE_REGEX = 329
    const val CODE_TAG = 330
    const val CODE_BRACKET = 331
    const val CODE_SELECTOR = 332
    const val CODE_CONSTANT = 333
    const val CODE_LIST = 334
    const val CODE_LINK = 335

    val colors = listOf(
        ARDUINO_TEXT to Color(0xFFDAE3E3),
        ARDUINO_COMMENT to Color(0xFF959FA0),
        ARDUINO_TYPE to Color(0xFF22B0B5),
        ARDUINO_FUNCTION to Color(0xFFF39C12),
        ARDUINO_LITERAL to Color(0xFF7FCBCD),
        ARDUINO_CONTROL to Color(0xFFC688C1),
        ARDUINO_DIRECTIVE to Color(0xFF65A2D8),
        CODE_TEXT to Color(0xFFD4D4D4),
        CODE_COMMENT to Color(0xFF6A9955),
        CODE_KEYWORD to Color(0xFF569CD6),
        CODE_CONTROL to Color(0xFFC586C0),
        CODE_FUNCTION to Color(0xFFDCDCAA),
        CODE_TYPE to Color(0xFF4EC9B0),
        CODE_VARIABLE to Color(0xFF9CDCFE),
        CODE_STRING to Color(0xFFCE9178),
        CODE_NUMBER to Color(0xFFB5CEA8),
        CODE_REGEX to Color(0xFFD16969),
        CODE_TAG to Color(0xFF569CD6),
        CODE_BRACKET to Color(0xFF808080),
        CODE_SELECTOR to Color(0xFFD7BA7D),
        CODE_CONSTANT to Color(0xFF4FC1FF),
        CODE_LIST to Color(0xFF6796E6),
        CODE_LINK to Color(0xFF3794FF),
    )
}

private fun ink(id: Int, bold: Boolean = false, italic: Boolean = false, strike: Boolean = false) =
    TextStyle.makeStyle(id, 0, bold, italic, strike)

/** A file type's colors: its plain text, each Prism4j token type, and keywords that take another color by their text. */
private class Palette(
    val plain: Long,
    val tokens: Map<String, Long>,
    val keywords: Map<String, Long> = emptyMap(),
) {
    fun keyword(text: String, fallback: Long) = keywords[text] ?: keywords[text.lowercase(Locale.ROOT)] ?: fallback
}

private val arduinoControl = listOf(
    "if", "else", "for", "while", "do", "switch", "case", "default", "break", "continue", "return", "goto", "try",
    "catch", "throw",
)

/** AVR jumps, calls, returns and skips: control flow, as if and while are in C. */
private val avrBranches = listOf(
    "rjmp", "ijmp", "eijmp", "jmp", "rcall", "icall", "eicall", "call", "ret", "reti", "cpse", "sbrc", "sbrs", "sbic",
    "sbis", "brbs", "brbc", "breq", "brne", "brcs", "brcc", "brsh", "brlo", "brmi", "brpl", "brge", "brlt", "brhs",
    "brhc", "brts", "brtc", "brvs", "brvc", "brie", "brid",
)

/** Arduino IDE 2: types and keywords teal, control flow pink, calls orange, values pale cyan, #directives blue. */
private val arduino = Palette(
    plain = ink(SyntaxInk.ARDUINO_TEXT),
    tokens = mapOf(
        "keyword" to ink(SyntaxInk.ARDUINO_TYPE),
        "sketch-type" to ink(SyntaxInk.ARDUINO_TYPE),
        "class-name" to ink(SyntaxInk.ARDUINO_TYPE),
        "function" to ink(SyntaxInk.ARDUINO_FUNCTION),
        "builtin" to ink(SyntaxInk.ARDUINO_FUNCTION),
        "label" to ink(SyntaxInk.ARDUINO_FUNCTION),
        "sketch-constant" to ink(SyntaxInk.ARDUINO_LITERAL),
        "constant" to ink(SyntaxInk.ARDUINO_LITERAL),
        "register" to ink(SyntaxInk.ARDUINO_LITERAL),
        "number" to ink(SyntaxInk.ARDUINO_LITERAL),
        "boolean" to ink(SyntaxInk.ARDUINO_LITERAL),
        "string" to ink(SyntaxInk.ARDUINO_LITERAL),
        "char" to ink(SyntaxInk.ARDUINO_LITERAL),
        "raw-string" to ink(SyntaxInk.ARDUINO_LITERAL),
        "macro" to ink(SyntaxInk.ARDUINO_DIRECTIVE),
        "directive" to ink(SyntaxInk.ARDUINO_DIRECTIVE),
        "macro-name" to ink(SyntaxInk.ARDUINO_TEXT),
        "comment" to ink(SyntaxInk.ARDUINO_COMMENT),
        "operator" to ink(SyntaxInk.ARDUINO_TEXT),
        "punctuation" to ink(SyntaxInk.ARDUINO_TEXT),
    ),
    keywords = (arduinoControl + avrBranches).associateWith { ink(SyntaxInk.ARDUINO_CONTROL) } +
        listOf("true", "false", "nullptr", "NULL").associateWith { ink(SyntaxInk.ARDUINO_LITERAL) },
)

/** VS Code Dark+ for HTML, CSS, JavaScript and JSON: blue tags and keywords, light blue names, orange strings. */
private val web = mapOf(
    // HTML
    "tag" to ink(SyntaxInk.CODE_TAG),
    "attr-name" to ink(SyntaxInk.CODE_VARIABLE),
    "attr-value" to ink(SyntaxInk.CODE_STRING),
    "entity" to ink(SyntaxInk.CODE_CONSTANT),
    "doctype" to ink(SyntaxInk.CODE_BRACKET),
    "prolog" to ink(SyntaxInk.CODE_BRACKET),
    "cdata" to ink(SyntaxInk.CODE_BRACKET),
    // CSS
    "selector" to ink(SyntaxInk.CODE_SELECTOR),
    "property" to ink(SyntaxInk.CODE_VARIABLE),
    "atrule" to ink(SyntaxInk.CODE_CONTROL),
    "rule" to ink(SyntaxInk.CODE_CONTROL),
    "important" to ink(SyntaxInk.CODE_CONTROL, bold = true),
    "url" to ink(SyntaxInk.CODE_STRING),
    "hexcode" to ink(SyntaxInk.CODE_NUMBER),
    // JavaScript and JSON
    "keyword" to ink(SyntaxInk.CODE_KEYWORD),
    "boolean" to ink(SyntaxInk.CODE_KEYWORD),
    "null" to ink(SyntaxInk.CODE_KEYWORD),
    "function" to ink(SyntaxInk.CODE_FUNCTION),
    "class-name" to ink(SyntaxInk.CODE_TYPE),
    "constant" to ink(SyntaxInk.CODE_CONSTANT),
    "string" to ink(SyntaxInk.CODE_STRING),
    "template-string" to ink(SyntaxInk.CODE_STRING),
    "regex" to ink(SyntaxInk.CODE_REGEX),
    "number" to ink(SyntaxInk.CODE_NUMBER),
    "operator" to ink(SyntaxInk.CODE_TEXT),
    "punctuation" to ink(SyntaxInk.CODE_TEXT),
    "comment" to ink(SyntaxInk.CODE_COMMENT),
    // CSS values and script variables, inside an HTML page.
    "style" to ink(SyntaxInk.CODE_STRING),
    "script" to ink(SyntaxInk.CODE_VARIABLE),
)

private val codeControl = listOf(
    "if", "else", "for", "while", "do", "switch", "case", "default", "break", "continue", "return", "try", "catch",
    "finally", "throw", "import", "export", "from", "await", "yield", "with", "elif", "except", "raise", "pass", "as",
).associateWith { ink(SyntaxInk.CODE_CONTROL) }

private fun webPalette(plain: Int) = Palette(ink(plain), web, codeControl)

private val html = webPalette(SyntaxInk.CODE_TEXT)
private val css = webPalette(SyntaxInk.CODE_STRING)
private val javascript = webPalette(SyntaxInk.CODE_VARIABLE)
private val json = Palette(
    ink(SyntaxInk.CODE_TEXT),
    web + mapOf("property" to ink(SyntaxInk.CODE_VARIABLE), "string" to ink(SyntaxInk.CODE_STRING)),
)

/** VS Code Dark+ for MicroPython. */
private val python = Palette(
    plain = ink(SyntaxInk.CODE_VARIABLE),
    tokens = mapOf(
        "keyword" to ink(SyntaxInk.CODE_KEYWORD),
        "boolean" to ink(SyntaxInk.CODE_KEYWORD),
        "builtin" to ink(SyntaxInk.CODE_TYPE),
        "class-name" to ink(SyntaxInk.CODE_TYPE),
        "function" to ink(SyntaxInk.CODE_FUNCTION),
        "decorator" to ink(SyntaxInk.CODE_FUNCTION),
        "string" to ink(SyntaxInk.CODE_STRING),
        "triple-quoted-string" to ink(SyntaxInk.CODE_STRING),
        "number" to ink(SyntaxInk.CODE_NUMBER),
        "operator" to ink(SyntaxInk.CODE_TEXT),
        "punctuation" to ink(SyntaxInk.CODE_TEXT),
        "comment" to ink(SyntaxInk.CODE_COMMENT),
    ),
    keywords = codeControl + listOf("None", "True", "False", "self").associateWith { ink(SyntaxInk.CODE_KEYWORD) },
)

/** VS Code Dark+ for Markdown notes. */
private val markdown = Palette(
    plain = ink(SyntaxInk.CODE_TEXT),
    tokens = mapOf(
        "title" to ink(SyntaxInk.CODE_KEYWORD, bold = true),
        "bold" to ink(SyntaxInk.CODE_KEYWORD, bold = true),
        "italic" to ink(SyntaxInk.CODE_CONTROL, italic = true),
        "strike" to ink(SyntaxInk.CODE_BRACKET, strike = true),
        "code" to ink(SyntaxInk.CODE_STRING),
        "url" to ink(SyntaxInk.CODE_LINK),
        "list" to ink(SyntaxInk.CODE_LIST),
        "blockquote" to ink(SyntaxInk.CODE_COMMENT),
        "hr" to ink(SyntaxInk.CODE_BRACKET),
        "punctuation" to ink(SyntaxInk.CODE_BRACKET),
        "comment" to ink(SyntaxInk.CODE_COMMENT),
    ),
)

/** Colors sketch files by type: C, C++ and AVR assembly sources, Python, the web bundle in data/, JSON and Markdown. */
internal object CppHighlighting {
    private val tokenizer by lazy { SketchGrammar.tokenizer() }

    /** The Prism4j grammar for a file named [name], or null for files shown as plain text, such as .txt. */
    fun grammarFor(name: String): String? = when (name.substringAfterLast('.', "").lowercase()) {
        "ino", "cpp", "cc", "cxx", "h", "hpp", "hh", "hxx" -> SketchGrammar.SKETCH_CPP
        "c" -> SketchGrammar.SKETCH_C
        "s" -> SketchGrammar.AVR_ASM
        "py" -> "python"
        "html", "htm", "svg", "xml" -> "markup"
        "css" -> "css"
        "js", "mjs" -> "javascript"
        "json" -> "json"
        "md" -> "markdown"
        else -> null
    }

    private fun paletteFor(grammar: String?): Palette? = when (grammar) {
        SketchGrammar.SKETCH_CPP, SketchGrammar.SKETCH_C, SketchGrammar.AVR_ASM -> arduino
        "python" -> python
        "markup" -> html
        "css" -> css
        "javascript" -> javascript
        "json" -> json
        "markdown" -> markdown
        else -> null
    }

    /** Sora spans for [source] in [language]: each run of text takes its innermost Prism4j token's color. */
    @Synchronized
    fun spans(source: String, language: String? = SketchGrammar.SKETCH_CPP): Spans {
        val spans = MappedSpans.Builder()
        var line = 0
        var column = 0
        var offset = 0
        val grammar = language?.let { tokenizer.grammar(it) }
        val palette = paletteFor(language)
        fun visit(nodes: List<Prism4j.Node>, style: Long, parent: String?) {
            for (node in nodes) {
                if (node is Prism4j.Syntax) {
                    val type = node.type()
                    val own = when {
                        palette == null -> style
                        // Quotes and = keep the attribute value's color, as VS Code shows them.
                        type == "punctuation" && parent == "attr-value" -> style
                        // An HTML tag's < > and / are grey, its name blue.
                        type == "punctuation" && parent == "tag" -> ink(SyntaxInk.CODE_BRACKET)
                        type == "keyword" -> palette.keyword(
                            source.substring(offset, offset + node.textLength()).trim(),
                            palette.tokens["keyword"] ?: style,
                        )
                        else -> palette.tokens[type] ?: style
                    }
                    visit(node.children(), own, type)
                    continue
                }
                spans.addIfNeeded(line, column, style)
                repeat(node.textLength()) {
                    if (source[offset++] == '\n') {
                        line++
                        column = 0
                    } else {
                        column++
                    }
                }
            }
        }
        if (source.isNotEmpty() && grammar != null && palette != null) {
            visit(tokenizer.tokenize(source, grammar), palette.plain, null)
        } else {
            spans.addIfNeeded(0, 0, TextStyle.makeStyle(EditorColorScheme.TEXT_NORMAL))
            line = source.count { it == '\n' }
        }
        spans.determine(line)
        return spans.build()
    }
}
