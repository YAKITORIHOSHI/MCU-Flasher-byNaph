package com.platformio.mcuflasher.sketches

import android.content.Context
import android.graphics.Typeface
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import com.platformio.mcuflasher.ui.theme.BlueInk
import com.platformio.mcuflasher.ui.theme.DeepNavy
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.Frost
import com.platformio.mcuflasher.ui.theme.IceBlue
import com.platformio.mcuflasher.ui.theme.Mist
import com.platformio.mcuflasher.ui.theme.NightBlue
import com.platformio.mcuflasher.ui.theme.OceanBlue
import com.platformio.mcuflasher.ui.theme.SlateBlue
import io.github.rosemoe.sora.lang.EmptyLanguage
import io.github.rosemoe.sora.lang.analysis.AnalyzeManager
import io.github.rosemoe.sora.lang.analysis.SimpleAnalyzeManager
import io.github.rosemoe.sora.lang.smartEnter.NewlineHandleResult
import io.github.rosemoe.sora.lang.smartEnter.NewlineHandler
import io.github.rosemoe.sora.lang.styling.Styles
import io.github.rosemoe.sora.text.CharPosition
import io.github.rosemoe.sora.text.Content
import io.github.rosemoe.sora.text.ContentReference
import io.github.rosemoe.sora.widget.CodeEditor
import io.github.rosemoe.sora.widget.component.EditorAutoCompletion
import io.github.rosemoe.sora.widget.schemes.EditorColorScheme
import io.github.rosemoe.sora.widget.schemes.SchemeDarcula

internal const val CODE_INDENT = "    "

/** The indent Enter adds after [before], the line up to the cursor: one level when its code opens a block. */
internal fun indentAdvance(before: CharSequence) =
    if (before.toString().substringBefore("//").trimEnd().endsWith('{')) CODE_INDENT.length else 0

/** The indent a `}` typed after [before] removes: one level when only indent precedes it. */
internal fun closingBraceCut(before: CharSequence) =
    if (before.isEmpty() || before.any { it != ' ' && it != '\t' }) 0
    else before.takeLastWhile { it == ' ' }.length.coerceIn(1, CODE_INDENT.length)

/** Sora's editor for Arduino C++ that, like IDEs, moves a `}` typed on a blank line back a level. */
internal class SketchCodeEditor(context: Context) : CodeEditor(context) {
    init {
        typefaceText = Typeface.MONOSPACE
        setTextSize(14f)
        colorScheme = sketchColors()
        setEditorLanguage(SketchLanguage())
        getComponent(EditorAutoCompletion::class.java).isEnabled = false
        contentDescription = "Arduino C++ code editor"
    }

    override fun commitText(text: CharSequence, applyAutoIndent: Boolean, applySymbolCompletion: Boolean) {
        val cursor = cursor
        val cut = if (text.length == 1 && text[0] == '}' && !cursor.isSelected) {
            closingBraceCut(this.text.getLine(cursor.leftLine).subSequence(0, cursor.leftColumn))
        } else 0
        if (cut == 0) return super.commitText(text, applyAutoIndent, applySymbolCompletion)
        val content = this.text
        content.beginBatchEdit()
        content.delete(cursor.leftLine, cursor.leftColumn - cut, cursor.leftLine, cursor.leftColumn)
        super.commitText(text, applyAutoIndent, applySymbolCompletion)
        content.endBatchEdit()
    }
}

private class SketchLanguage : EmptyLanguage() {
    private val analyzer = object : SimpleAnalyzeManager<Unit>() {
        override fun analyze(text: StringBuilder, delegate: Delegate<Unit>) = Styles(CppHighlighting.spans(text.toString()))
    }

    // Enter between `{` and `}` moves the brace below an indented line.
    private val newlineHandlers = arrayOf<NewlineHandler>(object : NewlineHandler {
        override fun matchesRequirement(text: Content, position: CharPosition, style: Styles?): Boolean {
            val line = text.getLine(position.line)
            return indentAdvance(line.subSequence(0, position.column)) > 0 && line.getOrNull(position.column) == '}'
        }

        override fun handleNewline(text: Content, position: CharPosition, style: Styles?, tabSize: Int): NewlineHandleResult {
            val indent = text.getLine(position.line).takeWhile { it == ' ' || it == '\t' }
            return NewlineHandleResult("\n$indent$CODE_INDENT\n$indent", indent.length + 1)
        }
    })

    override fun getAnalyzeManager(): AnalyzeManager = analyzer

    override fun getIndentAdvance(content: ContentReference, line: Int, column: Int) =
        indentAdvance(content.getLine(line).substring(0, column))

    override fun getNewlineHandlers() = newlineHandlers
}

private fun sketchColors() = SchemeDarcula().apply {
    for ((id, color) in listOf(
        EditorColorScheme.WHOLE_BACKGROUND to DeepNavy,
        EditorColorScheme.LINE_NUMBER_BACKGROUND to DeepNavy,
        EditorColorScheme.TEXT_NORMAL to Frost,
        EditorColorScheme.LINE_NUMBER to SlateBlue,
        EditorColorScheme.LINE_NUMBER_CURRENT to Mist,
        EditorColorScheme.LINE_DIVIDER to BlueInk,
        EditorColorScheme.CURRENT_LINE to BlueInk,
        EditorColorScheme.SELECTION_INSERT to FlasherMint,
        EditorColorScheme.SELECTION_HANDLE to FlasherMint,
        EditorColorScheme.SELECTED_TEXT_BACKGROUND to OceanBlue,
        EditorColorScheme.BLOCK_LINE to NightBlue,
        EditorColorScheme.BLOCK_LINE_CURRENT to SlateBlue,
        EditorColorScheme.SCROLL_BAR_THUMB to SlateBlue,
        EditorColorScheme.SCROLL_BAR_THUMB_PRESSED to Mist,
        EditorColorScheme.KEYWORD to IceBlue,
        EditorColorScheme.IDENTIFIER_VAR to Color(0xFFC0CCFA),
        EditorColorScheme.COMMENT to Color(0xFF90A9C8),
        EditorColorScheme.LITERAL to Color(0xFF99D5EA),
        EditorColorScheme.FUNCTION_NAME to Color(0xFFB2E4FA),
        EditorColorScheme.ANNOTATION to Color(0xFFC8C2F2),
    )) setColor(id, color.toArgb())
}
