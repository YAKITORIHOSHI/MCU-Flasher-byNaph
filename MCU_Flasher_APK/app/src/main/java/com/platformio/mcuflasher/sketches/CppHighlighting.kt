package com.platformio.mcuflasher.sketches

import io.github.rosemoe.sora.lang.styling.MappedSpans
import io.github.rosemoe.sora.lang.styling.Spans
import io.github.rosemoe.sora.lang.styling.TextStyle
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme
import io.noties.prism4j.Prism4j

// Sora color slots; sketchColors() in SketchCodeEditor.kt gives each its color.
private val cppStyles = mapOf(
    "keyword" to EditorColorScheme.KEYWORD,
    "boolean" to EditorColorScheme.KEYWORD,
    "constant" to EditorColorScheme.IDENTIFIER_VAR,
    "number" to EditorColorScheme.IDENTIFIER_VAR,
    "comment" to EditorColorScheme.COMMENT,
    "string" to EditorColorScheme.LITERAL,
    "char" to EditorColorScheme.LITERAL,
    "function" to EditorColorScheme.FUNCTION_NAME,
    "class-name" to EditorColorScheme.FUNCTION_NAME,
    "macro" to EditorColorScheme.ANNOTATION,
    "directive" to EditorColorScheme.ANNOTATION,
).mapValues { TextStyle.makeStyle(it.value) }

internal object CppHighlighting {
    private val tokenizer by lazy { SketchGrammar.tokenizer() }
    private val grammar by lazy { requireNotNull(tokenizer.grammar("cpp")) }

    /** Sora spans for [source]: each run of text takes its innermost Prism4j token's color. */
    @Synchronized
    fun spans(source: String): Spans {
        val spans = MappedSpans.Builder()
        var line = 0
        var column = 0
        var offset = 0
        fun visit(nodes: List<Prism4j.Node>, style: Long) {
            for (node in nodes) {
                if (node is Prism4j.Syntax) {
                    visit(node.children(), cppStyles[node.type()] ?: style)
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
        if (source.isNotEmpty()) visit(tokenizer.tokenize(source, grammar), TextStyle.makeStyle(EditorColorScheme.TEXT_NORMAL))
        spans.determine(line)
        return spans.build()
    }
}
