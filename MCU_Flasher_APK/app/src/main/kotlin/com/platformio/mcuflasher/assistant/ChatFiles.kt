package com.platformio.mcuflasher.assistant

import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.Charset
import java.util.Locale

/**
 * A file attached to a message. Its contents, ready for the model (a small JPEG of a picture, the text of anything
 * else), are kept beside the conversation under [id]; [bytes] is the size of the file the user chose.
 */
internal data class ChatFile(
    val id: String,
    val name: String,
    val picture: Boolean,
    val bytes: Long,
    /** Characters of text the model reads; 0 for a picture. */
    val chars: Int = 0,
    /** What the model does not get of the file, such as its middle, or null when it gets everything. */
    val note: String? = null,
)

/** A file waiting in the message box, with the contents the model will get. */
internal class AttachedFile(val file: ChatFile, val data: ByteArray)

/** A file that cannot be attached; the message tells the user why. */
internal class ChatFileRefused(message: String) : IOException(message)

/** The limits of a message's files, and what the model gets of each. */
internal object ChatFiles {
    const val MAX_FILES = 10
    /** All files of one message together stay below this many bytes. */
    const val MAX_TOTAL_BYTES = 50L * 1024 * 1024
    /** The longest text one file sends; a longer one sends its start and its end. */
    const val FILE_TEXT_CHARS = 120_000
    /** The text all files of one message send together, about 60k tokens. */
    const val MESSAGE_TEXT_CHARS = 240_000
    /** A rough token count for one picture of the size the app sends. */
    const val PICTURE_TOKENS = 1_500
    const val UNREADABLE = "The assistant reads pictures, PDFs, and text files such as code, logs and CSV."
    private const val HEAD_BYTES = 64 * 1024
    private const val MIN_SECRET_CHARS = 4

    fun size(bytes: Long): String = when {
        bytes < 1024 -> "$bytes B"
        bytes < 1024 * 1024 -> "${(bytes + 512) / 1024} KB"
        else -> String.format(Locale.ROOT, "%.1f MB", bytes / (1024.0 * 1024.0))
    }

    fun tokens(files: List<ChatFile>): Int = files.sumOf { if (it.picture) PICTURE_TOKENS else (it.chars + 3) / 4 }

    /** Text that fits in [limit] characters: all of it, or its start and end with a line that says what is left out. */
    fun fit(text: String, limit: Int): Pair<String, Boolean> {
        if (text.length <= limit) return text to false
        val half = limit / 2
        return joined(text.take(half), text.takeLast(half)) to true
    }

    /** The text of [file], read only as far as [limit] characters need, and whether its middle is left out. Null when it is not text. */
    fun text(file: File, limit: Int): Pair<String, Boolean>? {
        val length = file.length()
        // A character takes at most four bytes.
        val part = limit * 2L
        RandomAccessFile(file, "r").use { input ->
            fun read(from: Long, count: Long): ByteArray {
                input.seek(from)
                return ByteArray(minOf(count, length - from).toInt()).also(input::readFully)
            }
            val charset = charset(read(0, HEAD_BYTES.toLong()), length <= HEAD_BYTES) ?: return null
            if (length <= part * 2) return fit(decode(read(0, length), charset), limit)
            // A cut can fall inside a character: each part ends or begins at a line break instead.
            val head = decode(read(0, part), charset).take(limit / 2).substringBeforeLast('\n')
            val tail = decode(read((length - part) and 1L.inv(), part), charset).takeLast(limit / 2).substringAfter('\n')
            return joined(head, tail) to true
        }
    }

    private fun joined(head: String, tail: String) = "$head\n\n[… the middle of this file is left out …]\n\n$tail"

    /** How [head], a file's first bytes, is written, or null when it is not text. */
    private fun charset(head: ByteArray, whole: Boolean): Charset? {
        fun starts(vararg bytes: Int) = head.size >= bytes.size && bytes.indices.all { head[it] == bytes[it].toByte() }
        if (starts(0xFF, 0xFE)) return Charsets.UTF_16LE
        if (starts(0xFE, 0xFF)) return Charsets.UTF_16BE
        // Text holds no control characters but tabs, line ends, and the ESC of a log's colors.
        if (head.any { it in 0..31 && it.toInt() !in TEXT_CONTROLS }) return null
        // The last character may be cut off at the end of the head.
        val checked = if (whole) head else head.copyOf(head.indexOfLast { it >= 0 } + 1)
        return try {
            Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(checked))
            Charsets.UTF_8
        } catch (_: CharacterCodingException) {
            // Older Windows editors write one byte a character; a file with few letters in it is not text.
            val letters = head.count { it in 32..126 || it.toInt() in TEXT_CONTROLS }
            if (letters >= head.size * 0.7) WINDOWS else null
        }
    }

    private fun decode(bytes: ByteArray, charset: Charset) =
        String(bytes, charset).removePrefix("\uFEFF").replace("\r\n", "\n")

    /**
     * [text] with every value of [secrets] (Secret Key names with their values) replaced by its key's name, and how many keys
     * were found: what a Secret Key holds never goes to an AI provider.
     */
    fun hideSecrets(text: String, secrets: List<Pair<String, String>>): Pair<String, Int> {
        var shown = text
        var hidden = 0
        // The longest first, so a value that holds another one goes whole.
        for ((name, value) in secrets.sortedByDescending { it.second.length }) {
            if (value.trim().length < MIN_SECRET_CHARS || value !in shown) continue
            shown = shown.replace(value, "[Secret Key $name]")
            hidden++
        }
        return shown to hidden
    }

    private val TEXT_CONTROLS = setOf(8, 9, 10, 12, 13, 27)
    private val WINDOWS: Charset = Charset.forName("windows-1252")
}
