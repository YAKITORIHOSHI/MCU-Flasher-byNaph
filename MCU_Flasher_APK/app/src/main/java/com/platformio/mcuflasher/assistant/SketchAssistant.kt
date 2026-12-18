package com.platformio.mcuflasher.assistant

/** A whole file the assistant wrote, to replace the text of the tab with that name or to create it. */
internal data class FileEdit(val name: String, val text: String)

/** One SEARCH/REPLACE pair of an edit block: [search] is found in the file and becomes [replace]. */
internal data class TextChange(val search: String, val replace: String)

/** The changes one edit block makes to one file, applied in order. */
internal data class FilePatch(val name: String, val changes: List<TextChange>)

/**
 * One piece of a reply as shown: prose, or a fenced code block with its file name when it has one. A block the
 * reply never closed (it stopped at its length limit) is not [complete] and never changes a file. An [edit] block
 * holds SEARCH/REPLACE pairs instead of a whole file.
 */
internal data class ReplyPart(
    val text: String,
    val code: Boolean,
    val file: String? = null,
    val complete: Boolean = true,
    val edit: Boolean = false,
)

/** What applying a reply's changes did: the new text of each file it changed, and what could not be applied. */
internal data class EditPlan(val updated: Map<String, String>, val created: List<FileEdit>, val problems: List<String>)

/** What the assistant is told about the sketch, and how its replies turn into edits. */
internal object SketchAssistant {
    /** Characters of sketch text sent with each question; longer files are named but left out. */
    const val SKETCH_TEXT_LIMIT = 120_000
    /** The conversation is summarised once what it sends reaches this many tokens. */
    const val COMPACT_AT_TOKENS = 256_000
    /** The newest messages a compaction keeps word for word. */
    const val KEEP_AFTER_COMPACTION = 4
    /** Role of the message a compaction leaves in the chat; it carries the summary of everything before it. */
    const val SUMMARY_ROLE = "summary"

    private val fence = Regex("""```([^\n`]*)\n(.*?)(\n```|$)""", RegexOption.DOT_MATCHES_ALL)
    private val fileName = Regex("""(?:^|\s)file="?([^\s"`]+)"?""")
    private val editLanguage = Regex("""^\s*edit\b""", RegexOption.IGNORE_CASE)
    private val thinking = Regex("""(?s)<think>.*?(?:</think>|$)""")
    private val thoughts = Regex("""(?s)<think>(.*?)(?:</think>|$)""")
    private val change = Regex(
        """<{5,9} ?SEARCH[^\n]*\n(.*?)\n?={5,9}[^\n]*\n(.*?)\n?>{5,9} ?REPLACE""",
        RegexOption.DOT_MATCHES_ALL,
    )

    fun systemPrompt(
        sketch: String,
        board: String?,
        openTab: String,
        files: List<Pair<String, String>>,
        skills: List<String>,
        summary: String? = null,
        /** The main sketch is a .c file with its own main(): Arduino C, kept to plain C. */
        cSketch: Boolean = false,
        /** The main sketch is a .S file: a PLC sketch in AVR assembly. */
        plcSketch: Boolean = false,
    ): String = buildString {
        appendLine("You are the coding assistant in MCU Flasher for Android, an Arduino sketch editor that compiles")
        appendLine("sketches on the phone and uploads them over USB.")
        appendLine("Sketch: $sketch. Board selected in the app: ${board ?: "none yet"}. Open tab: $openTab.")
        appendLine()
        appendLine("You edit the sketch directly: the app applies your edit blocks to the editor as soon as your reply")
        appendLine("ends, and the user can undo them. Never paste a whole file into the chat to show a change.")
        appendLine("To change part of a file, write one fenced block per file whose first line is ```edit file=NAME")
        appendLine("and whose body holds one or more pairs like this:")
        appendLine("<<<<<<< SEARCH")
        appendLine("the exact lines to replace, copied from the file with a line or two of context")
        appendLine("=======")
        appendLine("the new lines")
        appendLine(">>>>>>> REPLACE")
        appendLine("Each SEARCH must match the file exactly once; an empty REPLACE deletes the lines.")
        appendLine("To create a new tab, or to rewrite most of a file, give the whole file in a block whose first line")
        appendLine("gives the language and the file name, like ```cpp file=$sketch. New tabs may be .ino, .h, .hpp,")
        appendLine(".cpp, .c, .S, .md or .txt, and Web Bundle files in data/. Never send a placeholder such as")
        appendLine("\"rest unchanged\". Other code examples go in blocks without file=. Explain each change in a sentence or two.")
        appendLine("The sketch keeps its main file and notes (.txt, .md) in its root, headers in src/h and src/hpp,")
        appendLine("sources in src/cpp, src/c and src/S, and its Web Bundle in data/. Name files by that path, such as")
        appendLine("file=src/h/Led.h, and include them by relative path, such as #include \"src/h/Led.h\" from the main file.")
        if (cSketch) {
            appendLine()
            appendLine("This sketch's main file is Arduino C: a .c file with its own int main(void) and while (1) loop,")
            appendLine("built with avr-gcc as PlatformIO does. Everything remains 100% C, with no C++ dependencies:")
            appendLine("no classes, no Arduino.h, String, Serial or other Arduino C++ library; use avr-libc headers such")
            appendLine("as <avr/io.h> and <util/delay.h>, and write registers directly. New source files are .c and .h.")
        }
        if (plcSketch) {
            appendLine()
            appendLine("This sketch is a PLC sketch: its main file is a .S in AVR assembly, built with avr-gcc for AVR boards")
            appendLine("(Uno, Nano, Mega). Write AVR assembly only, in GNU as syntax with #include <avr/io.h> and")
            appendLine("_SFR_IO_ADDR() for I/O registers, keep one .global main with its main: label, and add no C or C++")
            appendLine("sources. Helper routines go in .S files in src/S.")
        }
        appendLine("The chat shows your replies as Markdown (headings, bold, lists, tables, quotes, inline code and")
        appendLine("fenced code), so format answers with it; the skills below say more.")
        appendLine()
        skills.forEach { appendLine(it.trim()).appendLine() }
        if (!summary.isNullOrBlank()) {
            appendLine("Summary of the earlier part of this conversation:")
            appendLine(summary.trim())
            appendLine()
        }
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

    /** The messages since the latest compaction, ready for the API; the summary itself rides in the system prompt. */
    fun conversation(system: String, history: List<ChatMessage>): List<ChatMessage> =
        listOf(ChatMessage("system", system)) + sinceSummary(history)
            .filter { it.role == "user" || it.role == "assistant" }
            .map { if (it.role == "assistant") it.copy(content = visible(it.content)) else it }
            .filter { it.content.isNotBlank() }

    /** The latest compaction's summary, or null before the first one. */
    fun summary(history: List<ChatMessage>): String? = history.lastOrNull { it.role == SUMMARY_ROLE }?.content

    fun sinceSummary(history: List<ChatMessage>): List<ChatMessage> =
        history.drop(history.indexOfLast { it.role == SUMMARY_ROLE } + 1)

    /** A rough token count: about four characters a token for English and code. */
    fun tokens(text: String): Int = (text.length + 3) / 4

    fun tokens(messages: List<ChatMessage>): Int = messages.sumOf { tokens(it.content) + 4 }

    /**
     * Whether [history] plus the next question sends [COMPACT_AT_TOKENS] or more, and has older messages to fold
     * into a summary.
     */
    fun needsCompaction(system: String, history: List<ChatMessage>): Boolean =
        sinceSummary(history).size > KEEP_AFTER_COMPACTION && tokens(conversation(system, history)) >= COMPACT_AT_TOKENS

    /**
     * The request that summarises everything before the newest [KEEP_AFTER_COMPACTION] messages, together with the
     * previous summary. Long messages are cut, since the summary only needs what was asked, decided and changed.
     */
    fun compactionRequest(history: List<ChatMessage>): List<ChatMessage> {
        val recent = sinceSummary(history)
        val older = recent.dropLast(KEEP_AFTER_COMPACTION)
        val transcript = buildString {
            summary(history)?.let { appendLine("Earlier summary:").appendLine(it).appendLine() }
            for (message in older) {
                if (message.role != "user" && message.role != "assistant") continue
                val text = if (message.role == "assistant") visible(message.content) else message.content
                appendLine(if (message.role == "user") "User:" else "Assistant:")
                appendLine(if (text.length > COMPACTION_MESSAGE_CHARS) text.take(COMPACTION_MESSAGE_CHARS) + "\n[…cut]" else text)
                appendLine()
            }
        }
        return listOf(
            ChatMessage("system", "You summarise a conversation between a user and the coding assistant of an Arduino " +
                "sketch editor, so the assistant can continue it without the full text. Keep what the user asked for, " +
                "decisions, pin numbers, libraries, open problems and which files were changed and how. Leave out code " +
                "that is already in the files. Answer with the summary only, in short Markdown bullet points."),
            ChatMessage("user", transcript),
        )
    }

    /** Where a compaction cuts [history]: the messages it folds into its summary end before this index. */
    fun compactionCut(history: List<ChatMessage>): Int = history.size - KEEP_AFTER_COMPACTION

    /** Reasoning models think inside <think> tags first; the reply is what follows. */
    fun visible(reply: String): String = reply.replace(thinking, "").trimStart()

    /** What the model thought before it answered, or null when it showed no thinking. */
    fun thoughts(reply: String): String? =
        thoughts.findAll(reply).joinToString("\n\n") { it.groupValues[1].trim() }.takeIf(String::isNotBlank)

    /** Whether the reply is still inside its thinking. */
    fun stillThinking(reply: String): Boolean = reply.lastIndexOf("<think>") > reply.lastIndexOf("</think>")

    /** The files a reply gives in full, the last block winning when a name repeats. */
    fun fileEdits(reply: String): List<FileEdit> =
        parts(reply).filter { it.code && it.complete && !it.edit && it.file != null }
            .associateBy({ it.file!! }) { FileEdit(it.file!!, it.text) }
            .values.toList()

    /** The SEARCH/REPLACE blocks of a reply, in order; blocks the reply never closed are left out. */
    fun patches(reply: String): List<FilePatch> =
        parts(reply).filter { it.edit && it.complete && it.file != null }
            .map { FilePatch(it.file!!, changes(it.text)) }
            .filter { it.changes.isNotEmpty() }

    fun changes(block: String): List<TextChange> =
        change.findAll(block.replace("\r\n", "\n")).map { TextChange(it.groupValues[1], it.groupValues[2]) }.toList()

    /** Whether the reply changes any file. */
    fun changesFiles(reply: String): Boolean = fileEdits(reply).isNotEmpty() || patches(reply).isNotEmpty()

    /**
     * Works out what [reply] does to the sketch, whose tabs are [files] (name to text). Whole files replace their
     * tab or create a new one; edit blocks apply to the text as earlier blocks left it. A file whose edits do not all
     * match is left as it was and named in [EditPlan.problems].
     */
    fun plan(reply: String, files: List<Pair<String, String>>): EditPlan {
        val current = LinkedHashMap<String, String>()
        files.forEach { (name, text) -> current[name] = text }
        fun existing(name: String) = current.keys.firstOrNull { it.equals(name, ignoreCase = true) }
        val updated = LinkedHashMap<String, String>()
        val created = LinkedHashMap<String, String>()
        val problems = mutableListOf<String>()
        val failed = mutableSetOf<String>()
        for (part in parts(reply)) {
            if (!part.code || !part.complete || part.file == null) continue
            val name = existing(part.file) ?: created.keys.firstOrNull { it.equals(part.file, ignoreCase = true) }
            if (!part.edit) {
                val text = part.text.trimEnd('\n') + "\n"
                when {
                    name == null -> created[part.file] = text
                    name in created -> created[name] = text
                    else -> {
                        current[name] = text
                        updated[name] = text
                        failed -= name
                    }
                }
                continue
            }
            if (name == null) {
                problems += "${part.file} is not a tab of this sketch."
                continue
            }
            if (name in failed) continue
            val before = if (name in created) created.getValue(name) else current.getValue(name)
            var text = before
            for ((index, edit) in changes(part.text).withIndex()) {
                val next = replaceOnce(text, edit)
                if (next == null) {
                    problems += "Change ${index + 1} in $name did not match the file, so $name was left as it was."
                    failed += name
                    break
                }
                text = next
            }
            if (name in failed) {
                updated.remove(name)
                files.firstOrNull { it.first == name }?.let { current[name] = it.second }
                continue
            }
            if (name in created) created[name] = text else {
                current[name] = text
                updated[name] = text
            }
        }
        return EditPlan(updated, created.map { FileEdit(it.key, it.value) }, problems)
    }

    /**
     * Replaces the one place [edit] matches in [text]: exactly, or else line by line ignoring trailing spaces and
     * indentation. Null when it matches nowhere or more than once.
     */
    fun replaceOnce(text: String, edit: TextChange): String? {
        val source = text.replace("\r\n", "\n")
        if (edit.search.isEmpty()) return if (source.isBlank()) edit.replace + "\n" else null
        val first = source.indexOf(edit.search)
        if (first >= 0) {
            if (source.indexOf(edit.search, first + 1) >= 0) return null
            return source.substring(0, first) + edit.replace + source.substring(first + edit.search.length)
        }
        // Models often change indentation or trailing spaces; match whole lines with those ignored.
        val lines = source.split('\n')
        val wanted = edit.search.split('\n').map(String::trim)
        if (wanted.all(String::isEmpty)) return null
        val matches = (0..lines.size - wanted.size).filter { start ->
            wanted.indices.all { lines[start + it].trim() == wanted[it] }
        }
        val start = matches.singleOrNull() ?: return null
        if (edit.replace.isEmpty()) {
            return (lines.subList(0, start) + lines.subList(start + wanted.size, lines.size)).joinToString("\n")
        }
        // The new lines take the file's indentation where the model's differed, so tabs and spaces stay as they were.
        val searchLines = edit.search.split('\n')
        val firstText = searchLines.indices.firstOrNull { searchLines[it].isNotBlank() } ?: 0
        val modelIndent = searchLines[firstText].takeWhile { it == ' ' || it == '\t' }
        val fileIndent = lines[start + firstText].takeWhile { it == ' ' || it == '\t' }
        val replacement = edit.replace.split('\n').map { line ->
            if (modelIndent != fileIndent && line.startsWith(modelIndent) && line.isNotBlank()) {
                fileIndent + line.removePrefix(modelIndent)
            } else line
        }
        return (lines.subList(0, start) + replacement + lines.subList(start + wanted.size, lines.size)).joinToString("\n")
    }

    fun parts(reply: String): List<ReplyPart> {
        val text = visible(reply)
        val parts = mutableListOf<ReplyPart>()
        var at = 0
        for (match in fence.findAll(text)) {
            text.substring(at, match.range.first).trim().takeIf(String::isNotEmpty)?.let { parts += ReplyPart(it, false) }
            val info = match.groupValues[1]
            val file = fileName.find(info)?.groupValues?.get(1)
            parts += ReplyPart(
                match.groupValues[2], true, file,
                complete = match.groupValues[3].isNotEmpty(),
                edit = editLanguage.containsMatchIn(info),
            )
            at = match.range.last + 1
        }
        text.substring(at).trim().takeIf(String::isNotEmpty)?.let { parts += ReplyPart(it, false) }
        return parts
    }

    /** A conversation's title: the start of its first question. */
    fun title(history: List<ChatMessage>): String =
        history.firstOrNull { it.role == "user" }?.content?.lineSequence()?.firstOrNull { it.isNotBlank() }?.trim()
            ?.let { if (it.length > TITLE_CHARS) it.take(TITLE_CHARS - 1).trimEnd() + "…" else it } ?: "New conversation"

    private const val COMPACTION_MESSAGE_CHARS = 6_000
    private const val TITLE_CHARS = 70
}
