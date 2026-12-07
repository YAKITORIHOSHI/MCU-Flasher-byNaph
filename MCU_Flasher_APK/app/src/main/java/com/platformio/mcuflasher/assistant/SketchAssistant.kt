package com.platformio.mcuflasher.assistant

/** A whole file the assistant wrote, to replace the text of the tab with that name. */
internal data class FileEdit(val name: String, val text: String)

/**
 * One piece of a reply as shown: prose, or a fenced code block with its file name when it has one. A block the
 * reply never closed (it stopped at its length limit) is not [complete] and never replaces a file.
 */
internal data class ReplyPart(val text: String, val code: Boolean, val file: String? = null, val complete: Boolean = true)

/** What the assistant is told about the sketch, and how its replies turn into edits. */
internal object SketchAssistant {
    /** Characters of sketch text sent with each question; longer files are named but left out. */
    const val SKETCH_TEXT_LIMIT = 120_000
    /** Earlier messages sent with each question, so long chats stay within the model's context. */
    const val HISTORY_LIMIT = 12

    private val fence = Regex("""```([^\n`]*)\n(.*?)(\n```|$)""", RegexOption.DOT_MATCHES_ALL)
    private val fileName = Regex("""(?:^|\s)file="?([^\s"`]+)"?""")
    private val thinking = Regex("""(?s)<think>.*?(?:</think>|$)""")

    fun systemPrompt(
        sketch: String,
        board: String?,
        openTab: String,
        files: List<Pair<String, String>>,
        skills: List<String>,
    ): String = buildString {
        appendLine("You are the coding assistant in MCU Flasher for Android, an Arduino sketch editor that compiles")
        appendLine("sketches on the phone and uploads them over USB.")
        appendLine("Sketch: $sketch. Board selected in the app: ${board ?: "none yet"}. Open tab: $openTab.")
        appendLine()
        appendLine("To change the sketch, write every changed file in full, each in one fenced code block whose first")
        appendLine("line gives the language and the file name, like ```cpp file=$sketch. Use only the file names listed")
        appendLine("below. Never send a diff, part of a file or a placeholder such as \"rest unchanged\": the app replaces")
        appendLine("the whole tab with the block. Leave files you do not change out of your reply. Other code examples")
        appendLine("go in blocks without file=.")
        appendLine()
        skills.forEach { appendLine(it.trim()).appendLine() }
        appendLine("The sketch's files as they are in the editor now, unsaved changes included:")
        var room = SKETCH_TEXT_LIMIT
        for ((name, text) in files) {
            if (text.length > room) {
                appendLine("=== $name (${text.length} characters: too long to include; ask the user for the part you need)")
                continue
            }
            room -= text.length
            appendLine("=== $name")
            appendLine(text)
        }
    }

    /** The question with the latest history, ready for the API. */
    fun conversation(system: String, history: List<ChatMessage>): List<ChatMessage> =
        listOf(ChatMessage("system", system)) + history.takeLast(HISTORY_LIMIT)
            .map { if (it.role == "assistant") it.copy(content = visible(it.content)) else it }
            .filter { it.content.isNotBlank() }

    /** Reasoning models think inside <think> tags first; the reply is what follows. */
    fun visible(reply: String): String = reply.replace(thinking, "").trimStart()

    /** The files a reply gives in full, the last block winning when a name repeats. */
    fun fileEdits(reply: String): List<FileEdit> =
        parts(reply).filter { it.code && it.complete && it.file != null }
            .associateBy({ it.file!! }) { FileEdit(it.file!!, it.text) }
            .values.toList()

    fun parts(reply: String): List<ReplyPart> {
        val text = visible(reply)
        val parts = mutableListOf<ReplyPart>()
        var at = 0
        for (match in fence.findAll(text)) {
            text.substring(at, match.range.first).trim().takeIf(String::isNotEmpty)?.let { parts += ReplyPart(it, false) }
            val file = fileName.find(match.groupValues[1])?.groupValues?.get(1)
            parts += ReplyPart(match.groupValues[2], true, file, complete = match.groupValues[3].isNotEmpty())
            at = match.range.last + 1
        }
        text.substring(at).trim().takeIf(String::isNotEmpty)?.let { parts += ReplyPart(it, false) }
        return parts
    }
}
