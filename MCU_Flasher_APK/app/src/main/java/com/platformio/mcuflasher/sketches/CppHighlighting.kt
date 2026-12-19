package com.platformio.mcuflasher.sketches

import io.github.rosemoe.sora.lang.styling.MappedSpans
import io.github.rosemoe.sora.lang.styling.Spans
import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme
import io.noties.prism4j.Prism4j

// Sora color slots for Prism4j token types; sketchColors() in SketchCodeEditor.kt gives each its color.
private val tokenStyles = mapOf(
    // C, C++, Arduino, AVR assembly (.S) and Python
    "keyword" to TextStyle.makeStyle(EditorColorScheme.KEYWORD, 0, true, false, false),
    "sketch-type" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_NAME),
    "sketch-constant" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_VAR),
    "register" to TextStyle.makeStyle(EditorColorScheme.HTML_TAG),
    "label" to TextStyle.makeStyle(EditorColorScheme.FUNCTION_NAME, 0, true, false, false),
    "builtin" to TextStyle.makeStyle(EditorColorScheme.FUNCTION_NAME),
    "decorator" to TextStyle.makeStyle(EditorColorScheme.ANNOTATION),
    "raw-string" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "triple-quoted-string" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "boolean" to TextStyle.makeStyle(EditorColorScheme.KEYWORD),
    "null" to TextStyle.makeStyle(EditorColorScheme.KEYWORD),
    "constant" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_VAR),
    "number" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_VAR),
    "comment" to TextStyle.makeStyle(EditorColorScheme.COMMENT, 0, false, true, false),
    "string" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "char" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "template-string" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "regex" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "function" to TextStyle.makeStyle(EditorColorScheme.FUNCTION_NAME),
    "class-name" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_NAME),
    "macro" to TextStyle.makeStyle(EditorColorScheme.ANNOTATION),
    "directive" to TextStyle.makeStyle(EditorColorScheme.ANNOTATION),
    "operator" to TextStyle.makeStyle(EditorColorScheme.OPERATOR),
    // HTML and SVG
    "tag" to TextStyle.makeStyle(EditorColorScheme.HTML_TAG),
    "attr-name" to TextStyle.makeStyle(EditorColorScheme.ATTRIBUTE_NAME),
    "attr-value" to TextStyle.makeStyle(EditorColorScheme.ATTRIBUTE_VALUE),
    "entity" to TextStyle.makeStyle(EditorColorScheme.IDENTIFIER_VAR),
    "doctype" to TextStyle.makeStyle(EditorColorScheme.COMMENT),
    "prolog" to TextStyle.makeStyle(EditorColorScheme.COMMENT),
    "cdata" to TextStyle.makeStyle(EditorColorScheme.COMMENT),
    // CSS and JSON
    "selector" to TextStyle.makeStyle(EditorColorScheme.HTML_TAG),
    "property" to TextStyle.makeStyle(EditorColorScheme.ATTRIBUTE_NAME),
    "atrule" to TextStyle.makeStyle(EditorColorScheme.KEYWORD),
    "important" to TextStyle.makeStyle(EditorColorScheme.KEYWORD, 0, true, false, false),
    "url" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    // Markdown
    "title" to TextStyle.makeStyle(EditorColorScheme.KEYWORD, 0, true, false, false),
    "bold" to TextStyle.makeStyle(EditorColorScheme.TEXT_NORMAL, 0, true, false, false),
    "italic" to TextStyle.makeStyle(EditorColorScheme.TEXT_NORMAL, 0, false, true, false),
    "strike" to TextStyle.makeStyle(EditorColorScheme.COMMENT, 0, false, false, true),
    "code" to TextStyle.makeStyle(EditorColorScheme.LITERAL),
    "list" to TextStyle.makeStyle(EditorColorScheme.OPERATOR),
    "blockquote" to TextStyle.makeStyle(EditorColorScheme.COMMENT),
    "hr" to TextStyle.makeStyle(EditorColorScheme.COMMENT),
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

    /** Sora spans for [source] in [language]: each run of text takes its innermost Prism4j token's color. */
    @Synchronized
    fun spans(source: String, language: String? = SketchGrammar.SKETCH_CPP): Spans {
        val spans = MappedSpans.Builder()
        var line = 0
        var column = 0
        var offset = 0
        fun visit(nodes: List<Prism4j.Node>, style: Long) {
            for (node in nodes) {
                if (node is Prism4j.Syntax) {
                    visit(node.children(), tokenStyles[node.type()] ?: style)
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
        val plain = TextStyle.makeStyle(EditorColorScheme.TEXT_NORMAL)
        val grammar = language?.let { tokenizer.grammar(it) }
        if (source.isNotEmpty() && grammar != null) {
            visit(tokenizer.tokenize(source, grammar), plain)
        } else {
            spans.addIfNeeded(0, 0, plain)
            line = source.count { it == '\n' }
        }
        spans.determine(line)
        return spans.build()
    }
}
