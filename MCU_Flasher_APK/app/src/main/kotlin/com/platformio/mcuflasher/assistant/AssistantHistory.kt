package com.platformio.mcuflasher.assistant

import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/** One saved conversation with the assistant. */
internal data class Conversation(
    val id: String,
    val title: String,
    val createdAt: Long,
    val updatedAt: Long,
    val messages: List<ChatMessage>,
    /** The sketch it is about, as it was named when the conversation was last saved; null before January 2027. */
    val sketch: String? = null,
)

/** A conversation as the history list shows it, without its messages. */
internal data class ConversationInfo(val id: String, val title: String, val updatedAt: Long, val messages: Int)

/** A conversation found by its ID, in whichever sketch of the account it is. */
internal class FoundConversation(val conversation: Conversation, private val files: File) {
    fun file(id: String): ByteArray? = AssistantHistory.readFile(files, id)
}

/**
 * The assistant's past conversations, kept apart for each sketch of each account: one JSON file per conversation
 * under files/assistant-history/{account}/{sketch}/, with the files attached in it in the folder {conversation}.files
 * beside it.
 */
internal class AssistantHistory(private val root: File) {
    fun newId(): String = ConversationId.new()

    fun list(account: String, sketch: String): List<ConversationInfo> = synchronized(this) {
        folder(account, sketch).listFiles { file -> file.isFile && file.name.endsWith(SUFFIX) }.orEmpty()
            .mapNotNull { read(it) }
            .map { ConversationInfo(it.id, it.title, it.updatedAt, it.messages.count { m -> m.role == "user" || m.role == "assistant" }) }
            .sortedByDescending { it.updatedAt }
    }

    fun load(account: String, sketch: String, id: String): Conversation? = synchronized(this) {
        read(file(account, sketch, id))
    }

    /** The conversation the user names by [shown], the ID the app shows for it, in any sketch of [account]. */
    fun find(account: String, shown: String): FoundConversation? = synchronized(this) {
        File(root, key(account)).listFiles { file -> file.isDirectory }.orEmpty().firstNotNullOfOrNull { folder ->
            folder.list().orEmpty().firstOrNull { it.endsWith(SUFFIX) && ConversationId.of(it.removeSuffix(SUFFIX)) == shown }?.let { name ->
                read(File(folder, name))?.let { FoundConversation(it, File(folder, name.removeSuffix(SUFFIX) + FILES)) }
            }
        }
    }

    /** Keeps the contents of a file attached in conversation [id]. */
    fun putFile(account: String, sketch: String, id: String, file: AttachedFile) = synchronized(this) {
        val folder = files(account, sketch, id)
        if (!folder.isDirectory && !folder.mkdirs()) throw IOException("Could not keep ${file.file.name}.")
        File(folder, file.file.id).writeBytes(file.data)
    }

    /** What the model got of an attached file, or null when it is no longer on this phone. */
    fun file(account: String, sketch: String, id: String, file: String): ByteArray? = synchronized(this) {
        readFile(files(account, sketch, id), file)
    }

    /** Saves [messages] as conversation [id]; a conversation without a question is not kept. */
    fun save(account: String, sketch: String, id: String, messages: List<ChatMessage>) = synchronized(this) {
        val kept = messages.filter { it.content.isNotBlank() }
        if (kept.none { it.role == "user" }) return@synchronized
        val target = file(account, sketch, id)
        val created = read(target)?.createdAt ?: System.currentTimeMillis()
        val conversation = Conversation(id, SketchAssistant.title(kept), created, System.currentTimeMillis(), kept, sketch)
        target.parentFile?.let { if (!it.isDirectory && !it.mkdirs()) throw IOException("Could not keep the conversation.") }
        val stage = File(target.parentFile, ".${target.name}.part")
        stage.writeText(encode(conversation))
        if (!stage.renameTo(target)) {
            stage.delete()
            throw IOException("Could not keep the conversation.")
        }
    }

    fun delete(account: String, sketch: String, id: String) = synchronized(this) {
        val target = file(account, sketch, id)
        if (target.exists() && !target.delete()) throw IOException("Could not delete the conversation.")
        files(account, sketch, id).deleteRecursively()
    }

    fun deleteAll(account: String, sketch: String) = synchronized(this) {
        val folder = folder(account, sketch)
        if (folder.exists() && !folder.deleteRecursively()) throw IOException("Could not delete the conversations.")
    }

    /** A renamed sketch keeps its conversations. */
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

    private fun read(file: File): Conversation? = try {
        if (file.isFile) decode(file.readText()) else null
    } catch (_: RuntimeException) {
        // Broken JSON, a value of the wrong type or a number out of range: a damaged file, which the list skips.
        null
    } catch (_: IOException) {
        null
    }

    private fun folder(account: String, sketch: String) = File(File(root, key(account)), key(sketch.lowercase()))

    private fun file(account: String, sketch: String, id: String): File {
        require(id.matches(ID)) { "Not a conversation ID." }
        return File(folder(account, sketch), id + SUFFIX)
    }

    private fun files(account: String, sketch: String, id: String) =
        file(account, sketch, id).let { File(it.parentFile, id + FILES) }

    internal companion object {
        private const val SUFFIX = ".json"
        private const val FILES = ".files"

        fun readFile(folder: File, id: String): ByteArray? = try {
            File(folder, id).takeIf { id.matches(ID) && it.isFile }?.readBytes()
        } catch (_: IOException) {
            null
        }

        /*
         * The file is written and read field by field, never through Gson's reflection: the release build is shrunk
         * by R8, which renames these classes' fields and drops the List<ChatMessage> type, so a reflected read came
         * back with plain maps in the message list and the history list crashed on the first saved conversation.
         */
        fun encode(conversation: Conversation): String = JsonObject().apply {
            addProperty("id", conversation.id)
            addProperty("title", conversation.title)
            addProperty("createdAt", conversation.createdAt)
            addProperty("updatedAt", conversation.updatedAt)
            conversation.sketch?.let { addProperty("sketch", it) }
            add("messages", JsonArray().apply {
                for (message in conversation.messages) {
                    add(JsonObject().apply {
                        addProperty("role", message.role)
                        addProperty("content", message.content)
                        if (message.applied) addProperty("applied", true)
                        message.note?.let { addProperty("note", it) }
                        if (message.files.isNotEmpty()) add("files", JsonArray().apply { message.files.forEach { add(encode(it)) } })
                    })
                }
            })
        }.toString()

        private fun encode(file: ChatFile) = JsonObject().apply {
            addProperty("id", file.id)
            addProperty("name", file.name)
            addProperty("picture", file.picture)
            addProperty("bytes", file.bytes)
            addProperty("chars", file.chars)
            file.note?.let { addProperty("note", it) }
        }

        private fun decodeFile(element: JsonElement): ChatFile? {
            val file = element.takeIf { it.isJsonObject }?.asJsonObject ?: return null
            val id = file.text("id")?.takeIf { it.matches(ID) } ?: return null
            return ChatFile(
                id, file.text("name") ?: return null, file.flag("picture"), file.number("bytes") ?: 0L,
                (file.number("chars") ?: 0L).toInt(), file.text("note"),
            )
        }

        /** The conversation in [text], or null when the file is damaged or from another format. */
        fun decode(text: String): Conversation? {
            val json = JsonParser.parseString(text).takeIf { it.isJsonObject }?.asJsonObject ?: return null
            val id = json.text("id")?.takeIf { it.matches(ID) } ?: return null
            val messages = json.get("messages")?.takeIf { it.isJsonArray }?.asJsonArray ?: return null
            val kept = messages.mapNotNull { element ->
                val message = element.takeIf { it.isJsonObject }?.asJsonObject ?: return@mapNotNull null
                val role = message.text("role") ?: return@mapNotNull null
                val content = message.text("content") ?: return@mapNotNull null
                val files = message.get("files")?.takeIf { it.isJsonArray }?.asJsonArray?.mapNotNull(::decodeFile).orEmpty()
                ChatMessage(role, content, message.flag("applied"), message.text("note"), files)
            }
            val updated = json.number("updatedAt") ?: 0L
            return Conversation(id, json.text("title") ?: SketchAssistant.title(kept), json.number("createdAt") ?: updated, updated, kept, json.text("sketch"))
        }

        private fun JsonObject.flag(name: String): Boolean =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isBoolean }?.asBoolean ?: false

        private fun JsonObject.text(name: String): String? =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString

        private fun JsonObject.number(name: String): Long? =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asLong

        private val ID = Regex("[A-Za-z0-9-]+")

        /** A folder name that is safe on any file system and the same for the same text. */
        fun key(text: String): String {
            val digest = MessageDigest.getInstance("SHA-256").digest(text.toByteArray())
            return digest.take(12).joinToString("") { "%02x".format(it) }
        }
    }
}
