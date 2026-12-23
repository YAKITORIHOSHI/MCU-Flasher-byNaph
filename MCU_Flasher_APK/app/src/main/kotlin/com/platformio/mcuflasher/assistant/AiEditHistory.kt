package com.platformio.mcuflasher.assistant

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.File
import java.io.IOException
import java.util.UUID

/** One file an AI edit changed: its text before and after. A null [before] means the edit made the file. */
internal data class AiFileChange(val file: String, val before: String?, val after: String)

/**
 * One reply's edits as the editor took them, with the question that asked for them. [conversation] and [reply]
 * name the conversation and the reply (a hash of its text), so going back in a conversation can find its edits.
 */
internal data class AiEdit(
    val id: String,
    val time: Long,
    val request: String,
    val changes: List<AiFileChange>,
    val conversation: String? = null,
    val reply: String? = null,
    /** When the edit was taken back, or null while it stands. */
    val reverted: Long? = null,
)

/**
 * Every AI edit of a sketch, kept on this phone apart for each sketch of each account, as the desktop keeps them
 * inside each sketch: one JSON file per edit under files/ai-edits/{account}/{sketch}/. The newest [MAX_EDITS] stay.
 */
internal class AiEditHistory(private val root: File) {
    fun newId(): String = "e" + System.currentTimeMillis().toString(36) + UUID.randomUUID().toString().take(8).replace("-", "")

    /** Keeps [edit]; an edit too large to keep is refused with an IOException, and the oldest go past the limit. */
    fun record(account: String, sketch: String, edit: AiEdit) = synchronized(this) {
        if (edit.changes.isEmpty()) return@synchronized
        val size = edit.changes.sumOf { it.after.length + (it.before?.length ?: 0) }
        if (size > MAX_EDIT_CHARS) throw IOException("This edit is too large to keep in AI edits.")
        write(file(account, sketch, edit.id), edit)
        val kept = folder(account, sketch).listFiles { file -> file.isFile && file.name.endsWith(SUFFIX) }.orEmpty()
        if (kept.size > MAX_EDITS) {
            kept.mapNotNull { file -> read(file)?.let { file to it.time } ?: (file to 0L) }
                .sortedByDescending { it.second }
                .drop(MAX_EDITS)
                .forEach { it.first.delete() }
        }
    }

    /** The sketch's AI edits, newest first. */
    fun list(account: String, sketch: String): List<AiEdit> = synchronized(this) {
        folder(account, sketch).listFiles { file -> file.isFile && file.name.endsWith(SUFFIX) }.orEmpty()
            .mapNotNull { read(it) }
            .sortedWith(compareByDescending<AiEdit> { it.time }.thenByDescending { it.id })
    }

    /** Marks [ids] as taken back at [time]; they stay in the list. */
    fun markReverted(account: String, sketch: String, ids: Collection<String>, time: Long) = synchronized(this) {
        for (id in ids) {
            val target = file(account, sketch, id)
            val edit = read(target) ?: continue
            if (edit.reverted == null) write(target, edit.copy(reverted = time))
        }
    }

    fun clear(account: String, sketch: String) = synchronized(this) {
        val folder = folder(account, sketch)
        if (folder.exists() && !folder.deleteRecursively()) throw IOException("Could not clear the AI edits.")
    }

    /** A renamed sketch keeps its AI edits. */
    fun rename(account: String, from: String, to: String) = synchronized(this) {
        val old = folder(account, from)
        val new = folder(account, to)
        if (!old.isDirectory || old == new) return@synchronized
        if (new.exists()) {
            old.listFiles().orEmpty().forEach { it.renameTo(File(new, it.name)) }
            old.deleteRecursively()
        } else {
            new.parentFile?.mkdirs()
            old.renameTo(new)
        }
    }

    private fun write(target: File, edit: AiEdit) {
        target.parentFile?.let { if (!it.isDirectory && !it.mkdirs()) throw IOException("Could not keep the AI edit.") }
        val stage = File(target.parentFile, ".${target.name}.part")
        stage.writeText(encode(edit))
        if (!stage.renameTo(target)) {
            stage.delete()
            throw IOException("Could not keep the AI edit.")
        }
    }

    private fun read(file: File): AiEdit? = try {
        if (file.isFile) decode(file.readText()) else null
    } catch (_: RuntimeException) {
        null
    } catch (_: IOException) {
        null
    }

    private fun folder(account: String, sketch: String) =
        File(File(root, AssistantHistory.key(account)), AssistantHistory.key(sketch.lowercase()))

    private fun file(account: String, sketch: String, id: String): File {
        require(id.matches(ID)) { "Not an AI edit ID." }
        return File(folder(account, sketch), id + SUFFIX)
    }

    internal companion object {
        private const val SUFFIX = ".json"
        const val MAX_EDITS = 100
        /** About 8 MB of text; a sketch's files are far smaller. */
        private const val MAX_EDIT_CHARS = 4_000_000
        private val ID = Regex("[A-Za-z0-9]+")

        /** Written field by field, like AssistantHistory, because R8 renames the fields Gson would reflect on. */
        fun encode(edit: AiEdit): String = JsonObject().apply {
            addProperty("id", edit.id)
            addProperty("time", edit.time)
            addProperty("request", edit.request)
            edit.conversation?.let { addProperty("conversation", it) }
            edit.reply?.let { addProperty("reply", it) }
            edit.reverted?.let { addProperty("reverted", it) }
            add("changes", JsonArray().apply {
                for (change in edit.changes) {
                    add(JsonObject().apply {
                        addProperty("file", change.file)
                        change.before?.let { addProperty("before", it) }
                        addProperty("after", change.after)
                    })
                }
            })
        }.toString()

        fun decode(text: String): AiEdit? {
            val json = JsonParser.parseString(text).takeIf { it.isJsonObject }?.asJsonObject ?: return null
            val id = json.text("id")?.takeIf { it.matches(ID) } ?: return null
            val changes = json.get("changes")?.takeIf { it.isJsonArray }?.asJsonArray ?: return null
            val kept = changes.mapNotNull { element ->
                val change = element.takeIf { it.isJsonObject }?.asJsonObject ?: return@mapNotNull null
                val file = change.text("file") ?: return@mapNotNull null
                val after = change.text("after") ?: return@mapNotNull null
                AiFileChange(file, change.text("before"), after)
            }
            if (kept.isEmpty()) return null
            return AiEdit(
                id, json.number("time") ?: 0L, json.text("request").orEmpty(), kept,
                json.text("conversation"), json.text("reply"), json.number("reverted"),
            )
        }

        /** The key that ties an edit to the reply that made it. */
        fun replyKey(reply: String): String = AssistantHistory.key(reply)

        private fun JsonObject.text(name: String): String? =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString

        private fun JsonObject.number(name: String): Long? =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asLong
    }
}
